import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

import _paths

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

GIT_DIRS = ("git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
LINKED_DIRS = "/repo/.git/worktrees/topic\n/repo/.git\n"
PR_VIEW = ("gh", "pr", "view", "7", "--json", "headRefOid,baseRefName")
PR_FETCH = ("git", "fetch", "origin", "refs/pull/7/head")
FETCH_HEAD = ("git", "rev-parse", "--verify", "FETCH_HEAD")


def accept(argv, run):
    try:
        from accept import main
    except ModuleNotFoundError as exc:
        if exc.name != "accept":
            raise
        raise AssertionError("尚未實作驗收入口") from exc
    with contextlib.redirect_stdout(io.StringIO()) as output:
        status = main(argv, run=run)
    return status, output.getvalue()


class CheckoutTests(unittest.TestCase):
    def assert_stops(self, argv, outcomes, reason):
        commands = []

        def run_command(cmd):
            command = tuple(cmd)
            self.assertIn(command, outcomes, "出錯後不應執行後續指令")
            commands.append(command)
            code, output = outcomes[command]
            return subprocess.CompletedProcess(cmd, code, output)

        status, output = accept(argv, run_command)
        self.assertEqual(status, 1)
        self.assertIn(reason, output)
        self.assertEqual(commands, list(outcomes))

    def test_switch_failure_stops_before_head_check(self):
        self.assert_stops(["--branch", "topic", "--base", "origin/agent"], {
            GIT_DIRS: (0, LINKED_DIRS),
            ("git", "status", "--porcelain"): (0, ""),
            ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): (0, "a" * 40),
            ("git", "switch", "--detach", "a" * 40): (128, ""),
        }, "無法檢出目標提交（git 退出碼 128）")

    def test_dirty_worktree_stops_before_resolving_target(self):
        self.assert_stops(["--branch", "topic", "--base", "origin/agent"], {
            GIT_DIRS: (0, LINKED_DIRS),
            ("git", "status", "--porcelain"): (0, "?? pending.txt\n"),
        }, "工作樹含有未提交或未追蹤檔案")

    def test_pr_fetched_commit_mismatch_stops_before_switch(self):
        self.assert_stops(["--pr", "7"], {
            GIT_DIRS: (0, LINKED_DIRS),
            ("git", "status", "--porcelain"): (0, ""),
            PR_VIEW: (0, json.dumps({"headRefOid": "a" * 40, "baseRefName": "main"})),
            PR_FETCH: (0, ""),
            FETCH_HEAD: (0, "b" * 40),
        }, "PR 提交已變更")

    def test_invalid_pr_metadata_stops_before_fetch(self):
        for payload, detail in (
            ("非 JSON", "JSON 格式錯誤"),
            ("[]", "缺少有效的目標提交或基底分支"),
            (json.dumps({"headRefOid": "a" * 40}), "缺少有效的目標提交或基底分支"),
        ):
            with self.subTest(detail=detail):
                self.assert_stops(["--pr", "7"], {
                    GIT_DIRS: (0, LINKED_DIRS),
                    ("git", "status", "--porcelain"): (0, ""),
                    PR_VIEW: (0, payload),
                }, f"PR 資訊無法用於驗收：{detail}")

    def test_invalid_target_oid_stops_before_git_mutation(self):
        for argv, target_command, payload in (
            (["--pr", "7"], PR_VIEW, json.dumps({"headRefOid": "abcd", "baseRefName": "main"})),
            (["--branch", "topic", "--base", "origin/agent"], ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"), "abcd"),
        ):
            with self.subTest(argv=argv):
                self.assert_stops(argv, {
                    GIT_DIRS: (0, LINKED_DIRS),
                    ("git", "status", "--porcelain"): (0, ""),
                    target_command: (0, payload),
                }, "目標提交格式錯誤")

    def test_primary_worktree_is_rejected_before_checkout(self):
        def run_command(cmd):
            self.assertEqual(tuple(cmd), GIT_DIRS, "主工作樹應在其他指令前中止")
            return subprocess.CompletedProcess(cmd, 0, "/repo/.git\n/repo/.git\n")

        status, output = accept(["--branch", "topic", "--base", "origin/agent"], run_command)
        self.assertEqual(status, 1)
        self.assertIn("主工作樹", output)

    def test_head_mismatch_stops_before_checks(self):
        resolve = ["git", "rev-parse", "--verify", "refs/heads/topic^{commit}"]
        checkout = ["git", "switch", "--detach", "a" * 40]
        head = ["git", "rev-parse", "--verify", "HEAD"]

        def run_command(cmd):
            if cmd[0] == sys.executable or cmd[:2] in (["git", "log"], ["git", "ls-files"]):
                self.fail("HEAD 不符時不得執行驗收檢查")
            outputs = {GIT_DIRS: LINKED_DIRS, tuple(resolve): "a" * 40,
                       tuple(checkout): "", tuple(head): "b" * 40}
            return subprocess.CompletedProcess(cmd, 0, outputs.get(tuple(cmd), ""))

        status, output = accept(["--branch", "topic", "--base", "origin/agent"], run_command)
        self.assertEqual(status, 1)
        self.assertIn("HEAD", output)


class BranchBaseTests(unittest.TestCase):
    def test_branch_without_base_is_refused_before_any_command(self):
        def run_command(cmd):
            self.fail(f"沒有 --base 時不應執行任何指令：{cmd[0]}")

        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as exit_status:
            accept(["--branch", "topic"], run_command)
        self.assertEqual(exit_status.exception.code, 2)
        self.assertIn("--base", error.getvalue())


class ResultTests(unittest.TestCase):
    def assert_successful_scan(self, argv, checkout, expected_range, subject="驗收測試"):
        scanned = []

        def run_command(cmd):
            command = tuple(cmd)
            if command in checkout:
                output = checkout[command]
            elif command[:2] == ("git", "fetch") and "origin" in command:
                output = ""
            elif command[:2] == ("git", "log"):
                self.assertEqual(command[3:], (expected_range, "--"))
                scanned.append(command[2])
                output = subject if command[2] == "--format=%B" else "1+example@users.noreply.github.com"
            else:
                self.assertTrue(command[0] == sys.executable or command[:2] == ("git", "ls-files"))
                output = ""
            return subprocess.CompletedProcess(cmd, 0, output)

        status, output = accept(argv, run_command)
        self.assertEqual(status, 0, output)
        self.assertEqual(output.splitlines()[-1], "驗收通過")
        self.assertCountEqual(scanned, ["--format=%ae", "--format=%B"])

    def test_refresh_base_before_checks(self):
        for target in (["--branch", "topic", "--base", "origin/agent"], ["--pr", "7"],
                       ["--pr", "7", "--base", "refs/remotes/origin/agent"]):
            for missing in (False, True):
                with self.subTest(target=target, missing=missing):
                    root = Path(_paths.tmpdir())
                    remote = root / "remote"
                    local = root / "local"

                    def git(repo, *args):
                        return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

                    remote.mkdir()
                    git(remote, "init", "-q", "-b", "agent")
                    git(remote, "config", "user.name", "Test")
                    git(remote, "config", "user.email", "test@example.invalid")
                    git(remote, "commit", "-q", "--allow-empty", "-m", "old")
                    git(root, "clone", "-q", str(remote), str(local))
                    git(remote, "commit", "-q", "--allow-empty", "-m", "new")
                    latest = git(remote, "rev-parse", "HEAD")
                    if missing:
                        remote.rename(root / "offline")
                    oid = "a" * 40
                    checkout = {
                        GIT_DIRS: LINKED_DIRS,
                        ("git", "status", "--porcelain"): "",
                        ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): oid,
                        PR_VIEW: json.dumps({"headRefOid": oid, "baseRefName": "main" if "--base" in target else "agent"}),
                        PR_FETCH: "",
                        FETCH_HEAD: oid,
                        ("git", "switch", "--detach", oid): "",
                        ("git", "rev-parse", "--verify", "HEAD"): oid,
                    }
                    checks = []

                    def run(cmd):
                        command = tuple(cmd)
                        if command in checkout:
                            return subprocess.CompletedProcess(cmd, 0, checkout[command])
                        if command[0] == "git" and command[1] not in ("log", "ls-files"):
                            return subprocess.run(cmd, cwd=local, text=True, stdout=subprocess.PIPE,
                                                  stderr=subprocess.STDOUT)
                        checks.append(git(local, "rev-parse", "origin/agent"))
                        output = "1+example@users.noreply.github.com" if "--format=%ae" in cmd else ""
                        return subprocess.CompletedProcess(cmd, 0, output)

                    status, output = accept(target, run)
                    if missing:
                        self.assertEqual(checks, [])
                        self.assertNotEqual(status, 0, output)
                    else:
                        self.assertEqual(set(checks), {latest})
                        self.assertEqual(status, 0, output)

    def test_pr_scan_excludes_commits_already_in_remote_base(self):
        root = Path(_paths.tmpdir())
        remote, local, wt = root / "remote", root / "local", root / "wt"
        base = "milestone/v1.0.0"

        def git(repo, *args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

        def commit(email, subject):
            git(remote, "-c", "user.name=Test", "-c", f"user.email={email}",
                "commit", "-q", "--allow-empty", f"--author=Test <{email}>", "-m", subject)

        remote.mkdir()
        git(remote, "init", "-q", "-b", base)
        commit("test@example.invalid", "old")
        git(root, "clone", "-q", str(remote), str(local))
        git(local, "worktree", "add", "-q", "--detach", str(wt))
        commit("test@example.invalid", "merged")
        git(remote, "switch", "-q", "-c", "topic")
        commit("1+example@users.noreply.github.com", "topic")
        head = git(remote, "rev-parse", "HEAD")
        git(remote, "update-ref", "refs/pull/7/head", head)

        def run(cmd):
            if tuple(cmd) == PR_VIEW:
                payload = json.dumps({"headRefOid": head, "baseRefName": base})
                return subprocess.CompletedProcess(cmd, 0, payload)
            if cmd[0] == "git":
                return subprocess.run(cmd, cwd=wt, text=True, capture_output=True)
            return subprocess.CompletedProcess(cmd, 0, "")

        status, output = accept(["--pr", "7"], run)
        self.assertEqual(status, 0, output)
        self.assertEqual(git(wt, "rev-parse", "HEAD"), head)

    def test_pr_base_branch_sets_both_commit_ranges(self):
        self.assert_successful_scan(["--pr", "7"], {
            GIT_DIRS: LINKED_DIRS,
            ("git", "status", "--porcelain"): "",
            PR_VIEW: json.dumps({"headRefOid": "a" * 40, "baseRefName": "main"}),
            PR_FETCH: "",
            FETCH_HEAD: "a" * 40,
            ("git", "switch", "--detach", "a" * 40): "",
            ("git", "rev-parse", "--verify", "HEAD"): "a" * 40,
        }, "refs/remotes/origin/main..HEAD")

    def test_generic_hostname_like_commit_subject_is_allowed(self):
        sample = "_".join(("CYC", "SAMPLE"))
        self.assert_successful_scan(["--branch", "topic", "--base", "origin/agent"], {
            GIT_DIRS: LINKED_DIRS,
            ("git", "status", "--porcelain"): "",
            ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): "a" * 40,
            ("git", "switch", "--detach", "a" * 40): "",
            ("git", "rev-parse", "--verify", "HEAD"): "a" * 40,
        }, "origin/agent..HEAD", f"測試樣本 {sample}")

    def test_override_controls_scan_range(self):
        with self.subTest(base="release"):
            self.assert_successful_scan(["--branch", "topic", "--base", "release"], {
                GIT_DIRS: LINKED_DIRS,
                ("git", "status", "--porcelain"): "",
                ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): "a" * 40,
                ("git", "switch", "--detach", "a" * 40): "",
                ("git", "rev-parse", "--verify", "HEAD"): "a" * 40,
            }, "release..HEAD")

        with self.subTest(base="選項形式"):
            def run_command(cmd):
                self.fail(f"選項形式的基底不應觸發指令：{cmd[0]}")

            with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as exit_status:
                accept(["--branch", "topic", "--base=--output=ignored"], run_command)
            self.assertEqual(exit_status.exception.code, 2)
            self.assertIn("基底 ref 不得以連字號開頭", error.getvalue())

    def test_summary_requires_every_check_to_pass(self):
        checks = {
            (sys.executable, "-I", "-m", "unittest", "discover", "-s", "herdr-tracks/tests"): (0, ""),
            (sys.executable, "-I", "-m", "unittest", "discover", "-s", "worktree-tools/tests"): (0, ""),
            (sys.executable, "-I", "herdr-tracks/tests/test_privacy.py"): (0, ""),
            (sys.executable, "-I", "herdr-tracks/use/ghscan.py"): (0, ""),
            ("git", "log", "--format=%ae", "origin/agent..HEAD", "--"): (
                0, "123+example@users.noreply.github.com\n",
            ),
            ("git", "ls-files", "--", ":(glob)**/*.pyc"): (0, ""),
            ("git", "log", "--format=%B", "origin/agent..HEAD", "--"): (0, "驗收測試\n"),
        }
        checkout = {
            GIT_DIRS: (0, LINKED_DIRS),
            ("git", "status", "--porcelain"): (0, ""),
            ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): (0, "a" * 40),
            ("git", "switch", "--detach", "a" * 40): (0, ""),
            ("git", "rev-parse", "--verify", "HEAD"): (0, "a" * 40),
        }
        bad_outputs = {
            ("git", "log", "--format=%ae", "origin/agent..HEAD", "--"): (
                0, "example@" + "example.com\n",
            ),
            ("git", "ls-files", "--", ":(glob)**/*.pyc"): (0, "cache.pyc\n"),
            ("git", "log", "--format=%B", "origin/agent..HEAD", "--"): (
                0, "/ho" + "me/example/project\n",
            ),
        }
        for failing in (None, *checks):
            with self.subTest(failing=failing):
                outcomes = {**checkout, **checks}
                if failing is not None:
                    outcomes[failing] = bad_outputs.get(failing, (1, ""))
                calls = set()

                def run_command(cmd):
                    command = tuple(cmd)
                    calls.add(command)
                    if command[:2] == ("git", "fetch") and "origin" in command:
                        return subprocess.CompletedProcess(cmd, 0, "")
                    code, output = outcomes[command]
                    return subprocess.CompletedProcess(cmd, code, output)

                status, output = accept(["--branch", "topic", "--base", "origin/agent"], run_command)
                self.assertEqual(status, int(failing is not None))
                self.assertEqual(output.splitlines()[-1], "驗收通過" if failing is None else "驗收不通過")
                self.assertTrue(checks.keys() <= calls)
