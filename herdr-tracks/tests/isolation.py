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
_frames = []
_tl = threading.local()
_orig_run = None
_orig_stop = None
_running = []
_run_end = []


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


def _entries():
    try:
        return set(os.listdir(PRIVATE_TMP)) if PRIVATE_TMP else set()
    except OSError:
        return set()


def _remove(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            for d, _dirs, _files in os.walk(path):
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass
    return f"; could not remove it: {path}" if os.path.lexists(path) else ""


def _leftovers(names, when):
    msgs = []
    for name in sorted(names):
        path = os.path.join(PRIVATE_TMP, name)
        msgs.append(f"temp entry left {when}: {path}; remove it in the test (TemporaryDirectory or "
                    f"addCleanup(shutil.rmtree, ...)), child processes included (#385){_remove(path)}")
    return msgs


def tmpdir(**kw):
    if not _running:
        raise RuntimeError("isolation.tmpdir() needs a running test; use tempfile.TemporaryDirectory elsewhere (#385)")
    d = tempfile.mkdtemp(**kw)
    _running[-1].addCleanup(shutil.rmtree, d, True)
    return d


def on_run_end(fn, *args):
    _run_end.append((fn, args))


def check_run_end(result):
    while _run_end:
        fn, args = _run_end.pop()
        try:
            fn(*args)
        except OSError:
            pass
    for msg in _leftovers(_entries(), "after the test run"):
        try:
            raise IsolationError(msg)
        except IsolationError:
            result.addError(_RunEnd(), sys.exc_info())


class _RunEnd(unittest.TestCase):
    def runTest(self):
        pass

    def id(self):
        return "isolation.run_end"

    def __str__(self):
        return "private temp dir check (isolation, #385)"


def _guarded_stop(self):
    if not _frames:
        check_run_end(self)
    return _orig_stop(self)


def _guarded_run(self, result=None):
    if result is None:
        return _orig_run(self, result)
    env, cwd = dict(os.environ), os.getcwd()
    before = _entries()
    _frames.append([])
    _running.append(self)
    try:
        ret = _orig_run(self, result)
    finally:
        _running.pop()
        violations = _frames.pop()
    violations += _leftovers(_entries() - before, "by this test")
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
    global _orig_run, _orig_stop, PRIVATE_TMP, _ROOTS
    if _orig_run is not None:
        return
    _ROOTS = _roots()
    PRIVATE_TMP = os.path.realpath(tempfile.mkdtemp(prefix="ht-tests-"))
    atexit.register(_remove, PRIVATE_TMP)
    tempfile.tempdir = PRIVATE_TMP
    os.environ["TMPDIR"] = PRIVATE_TMP
    _orig_run = unittest.TestCase.run
    unittest.TestCase.run = _guarded_run
    _orig_stop = unittest.TestResult.stopTestRun
    unittest.TestResult.stopTestRun = _guarded_stop
    sys.addaudithook(_hook)
