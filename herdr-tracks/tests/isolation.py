"""Test isolation guard (#329), installed once by _paths in the outermost test process.

Every test run through unittest.TestCase.run is checked:
- os.environ and the cwd must be the same after the test (cleanups included) as before; a difference is a failure and is undone,
  so one test can never change what the next one sees (order dependence).
- No write (open for writing, os.open with write flags, mkdir, rename/replace/link/symlink target) may land in the shared temp
  dir or HOME, except inside this process's private temp dir (tempfile.tempdir points there) or the repo checkout. The write is
  refused with IsolationError and reported as a failure even if the test swallows the error.
Not covered: writes done by child processes (they do not run this hook)."""
import atexit
import os
import shutil
import sys
import tempfile
import threading
import unittest

REPO = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SHARED_TMP = os.path.realpath(tempfile.gettempdir())
PRIVATE_TMP = None
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_TARGET_EVENTS = {"os.mkdir": 0, "os.rename": 1, "os.replace": 1, "os.link": 1, "os.symlink": 1}
_frames = []                    # one list of violations per test currently running (nested runs push another)
_tl = threading.local()
_orig_run = None


class IsolationError(AssertionError):
    pass


def installed():
    return _orig_run is not None


def _roots():
    roots = {SHARED_TMP, os.path.realpath(os.path.expanduser("~"))}
    if os.path.isdir("/tmp"):
        roots.add(os.path.realpath("/tmp"))
    return roots


def _inside(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def shared_write(path):
    """True when writing path would touch a shared location (temp dir or HOME) outside the private temp dir and the repo."""
    if _inside(path, REPO) or (PRIVATE_TMP and _inside(path, PRIVATE_TMP)):
        return False
    return any(_inside(path, r) for r in _ROOTS)


def _resolve(p):
    if isinstance(p, int) or p is None:
        return None
    p = os.fsdecode(p)
    return os.path.realpath(os.path.abspath(p))


def _targets(event, args):
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        writing = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & _WRITE_FLAGS)
        return [path] if writing else []
    if event in _TARGET_EVENTS:
        return [args[_TARGET_EVENTS[event]]]
    return []


def _hook(event, args):
    if not _frames or (event != "open" and event not in _TARGET_EVENTS) or getattr(_tl, "busy", False):
        return
    _tl.busy = True
    try:
        for raw in _targets(event, args):
            path = _resolve(raw)
            if path and shared_write(path):
                msg = f"test wrote to a shared path ({event}): {path}; use tempfile (private temp dir) instead (#329)"
                _frames[-1].append(msg)
                raise IsolationError(msg)
    finally:
        _tl.busy = False


def _fail(test, result, msg):
    try:
        raise IsolationError(f"{test.id()}: {msg}")
    except IsolationError:
        result.addFailure(test, sys.exc_info())


def _guarded_run(self, result=None):
    if result is None:
        return _orig_run(self, result)
    env, cwd = dict(os.environ), os.getcwd()
    _frames.append([])
    try:
        ret = _orig_run(self, result)
    finally:
        violations = _frames.pop()
    now = dict(os.environ)
    if now != env:
        changed = sorted(k for k in set(env) | set(now) if env.get(k) != now.get(k))
        os.environ.clear()
        os.environ.update(env)
        violations.append(f"environment changed and not restored: {', '.join(changed)} (use mock.patch.dict or addCleanup) (#329)")
    try:
        here = os.getcwd()
    except OSError:
        here = None
    if here != cwd:
        os.chdir(cwd)
        violations.append(f"cwd changed and not restored: {here} (#329)")
    for msg in dict.fromkeys(violations):
        _fail(self, result, msg)
    return ret


_ROOTS = set()


def install():
    """Idempotent: private temp dir for this process, TestCase.run wrapper, audit hook (hooks cannot be removed, so only once)."""
    global _orig_run, PRIVATE_TMP, _ROOTS
    if _orig_run is not None:
        return
    _ROOTS = _roots()
    PRIVATE_TMP = os.path.realpath(tempfile.mkdtemp(prefix="ht-tests-"))
    atexit.register(shutil.rmtree, PRIVATE_TMP, True)
    tempfile.tempdir = PRIVATE_TMP
    _orig_run = unittest.TestCase.run
    unittest.TestCase.run = _guarded_run
    sys.addaudithook(_hook)
