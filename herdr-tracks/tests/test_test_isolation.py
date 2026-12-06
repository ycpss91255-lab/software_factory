"""Test-suite stability (#329): fixtures must not depend on the clock; tests must not leak env/cwd or write fixed shared paths.
Seams: fake CLI archives built under an advancing clock; the isolation guard installed on unittest.TestCase.run (env/cwd snapshot,
audit hook on writes under the shared temp dir and HOME). Bypass tests: a sample test that writes /tmp/<fixed name> and one that
sets a global env var without restoring it; both must be reported as failures and leave nothing behind.
Temp cleanup (#385): every entry a test leaves in the private temp dir (its own mkdtemp, a git repo made by a child process,
a cleanup that failed and was swallowed) is a failure and is removed; the private temp dir must be empty when the run ends.
Not catchable here: writes done by child processes outside the temp dir; leftovers of a run that is killed;
races that only appear under specific machine load."""
import _paths  # noqa: F401
import hashlib
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import image_helpers as ih
import isolation
import sandbox_image as si


def advancing_clock():
    """time.time that moves 2 s forward on every call, so any timestamp baked into a fixture changes between calls."""
    ticks = itertools.count(1_700_000_000, 2)
    return mock.patch.object(time, "time", side_effect=lambda: float(next(ticks)))


class ArchiveClockTest(unittest.TestCase):
    def test_archive_bytes_do_not_depend_on_the_clock(self):
        with advancing_clock():
            for n in si.CLIS:
                with self.subTest(n):
                    self.assertEqual(ih.archive_bytes(n), ih.archive_bytes(n))

    def test_pinned_sha_matches_a_later_download(self):
        with advancing_clock():
            pinned = ih.fake_versions()
            fetch = ih.Fetcher()
            for n in si.CLIS:
                with self.subTest(n):
                    d = tempfile.mkdtemp()
                    self.addCleanup(shutil.rmtree, d, True)
                    dest = os.path.join(d, n + ".tgz")
                    fetch(pinned[n]["url"], dest)
                    with open(dest, "rb") as f:
                        self.assertEqual(hashlib.sha512(f.read()).hexdigest(), pinned[n]["sha512"])


def run_sample(body):
    """Run body(self) as a one-off test case (defined here so discovery never collects it) and return its TestResult."""
    sample = type("Sample", (unittest.TestCase,), {"test_sample": body})("test_sample")
    result = unittest.TestResult()
    sample.run(result)
    return result


def problems(result):
    return [str(e[1]) for e in result.failures + result.errors]


class GuardTest(unittest.TestCase):
    def fixed_name(self, root):
        return os.path.join(root, "herdr-tracks-fixed-329.txt")

    def test_guard_is_installed_by_paths(self):
        self.assertTrue(isolation.installed())
        self.assertNotEqual(os.path.realpath(tempfile.gettempdir()), os.path.realpath(isolation.SHARED_TMP))

    def test_bypass_writing_a_fixed_name_in_the_shared_temp_dir_fails(self):
        path = self.fixed_name(isolation.SHARED_TMP)

        def body(_t):
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
        res = run_sample(body)
        self.assertTrue(any(path in p for p in problems(res)), problems(res))
        self.assertFalse(os.path.exists(path))

    def test_bypass_mkdir_with_a_fixed_name_in_the_shared_temp_dir_fails(self):
        path = self.fixed_name(isolation.SHARED_TMP) + ".d"
        res = run_sample(lambda _t: os.mkdir(path))
        self.assertTrue(any(path in p for p in problems(res)), problems(res))
        self.assertFalse(os.path.exists(path))

    def test_bypass_writing_into_home_fails(self):
        home = os.path.realpath(os.path.expanduser("~"))
        if home == isolation.REPO or home.startswith(isolation.REPO + os.sep) or isolation.REPO.startswith(home + os.sep):
            self.skipTest("HOME and the repo overlap here; the HOME rule is covered on machines where they do not")
        path = self.fixed_name(home)
        res = run_sample(lambda _t: open(path, "a").close())
        self.assertTrue(any(path in p for p in problems(res)), problems(res))
        self.assertFalse(os.path.exists(path))

    def test_bypass_swallowed_write_error_is_still_reported(self):
        path = self.fixed_name(isolation.SHARED_TMP)

        def body(_t):
            try:
                open(path, "w").close()
            except Exception:
                pass
        res = run_sample(body)
        self.assertTrue(any(path in p for p in problems(res)), problems(res))

    def test_bypass_global_env_change_without_restore_fails_and_is_undone(self):
        os.environ.pop("HT_LEAK_329", None)
        res = run_sample(lambda _t: os.environ.__setitem__("HT_LEAK_329", "1"))
        self.assertTrue(any("HT_LEAK_329" in p for p in problems(res)), problems(res))
        self.assertNotIn("HT_LEAK_329", os.environ)

    def test_bypass_removed_env_var_is_reported_and_put_back(self):
        with mock.patch.dict(os.environ, {"HT_KEEP_329": "v"}):
            res = run_sample(lambda _t: os.environ.pop("HT_KEEP_329"))
            self.assertTrue(any("HT_KEEP_329" in p for p in problems(res)), problems(res))
            self.assertEqual(os.environ.get("HT_KEEP_329"), "v")

    def test_bypass_cwd_change_without_restore_fails_and_is_undone(self):
        here, d = os.getcwd(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        res = run_sample(lambda _t: os.chdir(d))
        self.assertTrue(any("cwd" in p for p in problems(res)), problems(res))
        self.assertEqual(os.getcwd(), here)

    def test_restored_env_and_private_temp_files_pass(self):
        def body(t):
            p = mock.patch.dict(os.environ, {"HT_OK_329": "1"})
            p.start()
            t.addCleanup(p.stop)
            d = tempfile.mkdtemp()
            t.addCleanup(shutil.rmtree, d, True)
            with open(os.path.join(d, "f"), "w", encoding="utf-8") as f:
                f.write("x")
            fd, name = tempfile.mkstemp()
            os.close(fd)
            os.remove(name)
        res = run_sample(body)
        self.assertEqual(problems(res), [])
        self.assertTrue(res.wasSuccessful())


def leaked(res, path):
    return any(path in p and "#385" in p for p in problems(res))


class TempCleanupTest(unittest.TestCase):
    """#385: a test must remove what it creates in the private temp dir; the guard reports and removes leftovers."""

    def test_children_inherit_the_private_temp_dir(self):
        self.assertEqual(os.path.realpath(os.environ.get("TMPDIR", "")), isolation.PRIVATE_TMP)

    def test_bypass_mkdtemp_without_cleanup_fails_and_is_removed(self):
        made = []
        res = run_sample(lambda _t: made.append(tempfile.mkdtemp()))
        self.assertTrue(leaked(res, made[0]), problems(res))
        self.assertFalse(os.path.exists(made[0]))

    def test_bypass_mkstemp_file_without_cleanup_fails(self):
        made = []

        def body(_t):
            fd, name = tempfile.mkstemp()
            os.close(fd)
            made.append(name)
        res = run_sample(body)
        self.assertTrue(leaked(res, made[0]), problems(res))
        self.assertFalse(os.path.exists(made[0]))

    def test_bypass_git_repo_left_by_a_child_process_fails(self):
        out = []

        def body(_t):
            p = subprocess.run(["bash", "-c", 'd="$(mktemp -d)" && git init -q "$d" && echo "$d"'],
                               capture_output=True, text=True, check=True)
            out.append(os.path.realpath(p.stdout.strip()))
        res = run_sample(body)
        self.assertTrue(out[0].startswith(isolation.PRIVATE_TMP + os.sep), out)
        self.assertTrue(leaked(res, out[0]), problems(res))
        self.assertFalse(os.path.exists(out[0]))

    def test_bypass_python_child_mkdtemp_fails(self):
        out = []

        def body(_t):
            p = subprocess.run([sys.executable, "-I", "-c", "import tempfile; print(tempfile.mkdtemp())"],
                               capture_output=True, text=True, check=True)
            out.append(os.path.realpath(p.stdout.strip()))
        res = run_sample(body)
        self.assertTrue(leaked(res, out[0]), problems(res))
        self.assertFalse(os.path.exists(out[0]))

    def test_bypass_swallowed_cleanup_failure_fails(self):
        made = []

        def swallow(d):
            try:
                os.rmdir(d)                     # not empty: fails, and the error is swallowed
            except OSError:
                pass

        def body(t):
            d = tempfile.mkdtemp()
            made.append(d)
            os.makedirs(os.path.join(d, "box", ".git"))
            t.addCleanup(swallow, d)
        res = run_sample(body)
        self.assertTrue(leaked(res, made[0]), problems(res))
        self.assertFalse(os.path.exists(made[0]))

    def test_bypass_read_only_leftover_is_still_removed(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores directory permissions")
        made = []

        def body(t):
            d = tempfile.mkdtemp()
            made.append(d)
            sub = os.path.join(d, "ro")
            os.makedirs(sub)
            open(os.path.join(sub, "f"), "w").close()
            os.chmod(sub, 0o500)
            t.addCleanup(shutil.rmtree, d, True)    # fails inside ro/ and ignore_errors swallows it
        res = run_sample(body)
        self.assertTrue(leaked(res, made[0]), problems(res))
        self.assertFalse(os.path.exists(made[0]))

    def test_entries_made_before_the_test_are_not_blamed(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        res = run_sample(lambda _t: None)
        self.assertEqual(problems(res), [])

    def test_run_end_check_reports_and_removes_leftovers(self):
        fake = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fake, True)
        left = os.path.join(fake, "tmpleft")
        os.makedirs(os.path.join(left, ".git"))
        res = unittest.TestResult()
        with mock.patch.object(isolation, "PRIVATE_TMP", fake):
            isolation.check_run_end(res)
        self.assertFalse(res.wasSuccessful())
        self.assertTrue(any(left in p and "#385" in p for p in problems(res)), problems(res))
        self.assertEqual(os.listdir(fake), [])

    def test_run_end_check_passes_when_empty(self):
        fake = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fake, True)
        res = unittest.TestResult()
        with mock.patch.object(isolation, "PRIVATE_TMP", fake):
            isolation.check_run_end(res)
        self.assertTrue(res.wasSuccessful())

    def test_paths_tmpdir_is_removed_and_passes_the_guard(self):
        made = []
        res = run_sample(lambda _t: made.append(_paths.tmpdir(prefix="ht-385-")))
        self.assertEqual(problems(res), [])
        self.assertTrue(made[0].startswith(isolation.PRIVATE_TMP + os.sep), made)
        self.assertFalse(os.path.exists(made[0]))

    def test_paths_tmpdir_needs_a_running_test(self):
        saved = list(isolation._running)
        isolation._running.clear()
        try:
            with self.assertRaises(RuntimeError):
                _paths.tmpdir()
        finally:
            isolation._running[:] = saved

    def test_run_end_cleanup_runs_before_the_empty_check(self):
        fake = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fake, True)
        shared = os.path.join(fake, "tmpshared.json")
        open(shared, "w").close()
        res = unittest.TestResult()
        with mock.patch.object(isolation, "PRIVATE_TMP", fake), mock.patch.object(isolation, "_run_end", []):
            isolation.on_run_end(os.unlink, shared)
            isolation.check_run_end(res)
        self.assertEqual(problems(res), [])
        self.assertEqual(os.listdir(fake), [])

    def test_run_end_cleanup_that_fails_still_leaves_a_reported_leftover(self):
        fake = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fake, True)
        left = os.path.join(fake, "tmpleft.json")
        open(left, "w").close()
        res = unittest.TestResult()
        with mock.patch.object(isolation, "PRIVATE_TMP", fake), mock.patch.object(isolation, "_run_end", []):
            isolation.on_run_end(os.unlink, os.path.join(fake, "missing"))
            isolation.check_run_end(res)
        self.assertTrue(any(left in p and "#385" in p for p in problems(res)), problems(res))
        self.assertEqual(os.listdir(fake), [])

    def test_run_end_check_is_wired_to_stop_test_run(self):
        self.assertIs(unittest.TestResult.stopTestRun, isolation._guarded_stop)


if __name__ == "__main__":
    unittest.main()
