import subprocess
from pathlib import Path

import _paths
import lead_run
from init_helpers import fake_gh_login
from test_accept_replay import IDENT
from test_expand import Env, issue
from test_lead_new_attempt import BranchIO, ROOT, closed, final
from test_lead_run import FakeHerdr, FakeIO, RESOLVED


def setUpModule():
    fake_gh_login()


class ResumeBuilderTest(Env):
    def setUp(self):
        super().setUp()
        self.gh.issues[7] = issue(7)
        self.command("dispatch", "--config", self.cfg, "--slug", "demo",
                     "--ws", self.ws, "--cwd", self.tmp, "--base", "agent")
        self.root = Path(self.ws, "worktree", "7", "demo")
        self.root.mkdir(parents=True)
        self.git("init", "-b", "agent")
        self.git("commit", "--allow-empty", "-m", "baseline")
        self.git("update-ref", "refs/remotes/origin/agent", "HEAD")
        self.git("switch", "-c", "feat/7-demo")

    def command(self, *args):
        rc, out, err = self.call(*args, "--issue", "7", "--state", self.state)
        self.assertEqual(rc, 0, out + err)

    def git(self, *args):
        return subprocess.check_output(["git", *IDENT, *args], cwd=self.root, text=True,
                                       stderr=subprocess.STDOUT).strip()

    def resume(self):
        self.command("pause", "--reason", "等待確認")
        self.command("resume")

    def task(self, retry=False):
        tasks = []

        def drive(argv):
            self.assertTrue(argv[argv.index("--name") + 1].endswith("-builder"))
            tasks.append(Path(argv[argv.index("--task-file") + 1]).read_text())
            raise KeyboardInterrupt

        def shell(argv, timeout=None):
            self.assertEqual(argv[0], "git")
            result = subprocess.run(argv, cwd=self.root, capture_output=True, text=True, timeout=timeout)
            return result.returncode, result.stdout

        io = BranchIO({ROOT: closed(409, ROOT)}, [final(409)]) if retry else FakeIO()
        runner = lead_run.Runner(io, drive, shell, io.pr_snapshot, RESOLVED, 7, "demo", "o/r",
                                 self.ws, self.tmp, str(Path(self.ws, ".box")), "herdr_drive.py",
                                 "w1", base="agent", config=self.cfg, herdr_run=FakeHerdr())
        if retry:
            runner.bind(io)
            runner.resume_state(7)
        with self.assertRaises(KeyboardInterrupt):
            runner.verify(7)
        return tasks[0]

    def retry_worktree(self):
        retry = self.root.with_name("demo-r2")
        self.git("worktree", "add", "-b", ROOT + "-r2", str(retry), "origin/agent")
        return retry

    def test_unpaused_retry_excludes_previous_snapshot(self):
        self.git("commit", "--allow-empty", "-m", "初次報價")
        old = self.git("rev-parse", "HEAD")
        (self.root / "quote.csv").touch()
        self.resume()
        self.assertIn("quote.csv", self.task())
        self.retry_worktree()
        task = self.task(retry=True)
        self.assertIn(ROOT + "-r2", task)
        self.assertEqual([p for p in ("初次報價", old[:7], "quote.csv") if p in task], [])

    def test_resume_only_lists_retry_progress(self):
        self.git("commit", "--allow-empty", "-m", "初次試算")
        old = self.git("rev-parse", "HEAD")
        (self.root / "old.csv").touch()
        retry = self.retry_worktree()
        self.git("-C", str(retry), "commit", "--allow-empty", "-m", "重新計價")
        new = self.git("-C", str(retry), "rev-parse", "HEAD")
        (retry / "retry.csv").touch()
        self.assertIn(ROOT + "-r2", self.task(retry=True))
        self.resume()
        task = self.task(retry=True)
        commits = [title for sha, title in ((old, "初次試算"), (new, "重新計價"))
                   if sha[:7] in task or title in task]
        with self.subTest(progress="提交"):
            self.assertEqual(commits, ["重新計價"])
        with self.subTest(progress="檔案"):
            self.assertEqual([p for p in ("old.csv", "retry.csv") if p in task], ["retry.csv"])

    def test_resume_attaches_branch_progress_only_after_pause(self):
        original = self.task()
        tracked = self.root / "subtotal.py"
        tracked.write_text("total = 1\n")
        self.git("add", tracked.name)
        self.git("commit", "-m", "feat(calc): 新增小計（#7）", "-m", "測試結果：Ran 17 tests\nOK (skipped=2)")
        head = self.git("rev-parse", "HEAD")
        tracked.write_text("total = 2\n")
        (self.root / "pending.txt").touch()
        self.assertEqual(original, self.task())
        self.resume()
        task = self.task()
        with self.subTest(marker="分支提交"):
            self.assertTrue(head[:7] in task or "新增小計" in task, "缺少分支提交")
        for marker in ("Ran 17 tests", "OK (skipped=2)", tracked.name, "pending.txt"):
            with self.subTest(marker=marker):
                self.assertTrue(marker in task, f"缺少 {marker}")

    def test_resume_lists_every_branch_commit_and_modified_base_file(self):
        settings = self.root / "settings.ini"
        settings.write_text("tax = 5\n")
        self.git("add", settings.name)
        self.git("commit", "-m", "目標分支既有設定")
        self.git("update-ref", "refs/remotes/origin/agent", "HEAD")
        commits = []
        for subject in ("feat(calc): 新增折扣（#7）", "feat(calc): 新增運費（#7）"):
            self.git("commit", "--allow-empty", "-m", subject)
            commits.append((subject, self.git("rev-parse", "HEAD")))
        settings.write_text("tax = 8\n")
        self.resume()
        task = self.task()
        for subject, head in commits:
            with self.subTest(commit=subject):
                self.assertTrue(head[:7] in task or subject in task, f"缺少提交 {subject}")
        with self.subTest(modified=settings.name):
            self.assertTrue(settings.name in task, "缺少未提交的 settings.ini")

    def test_first_task_uses_files_present_at_resume(self):
        before = self.root / "before-resume.txt"
        after = self.root / "after-resume.txt"
        before.touch()
        self.resume()
        before.rename(after)
        task = self.task()
        self.assertEqual([p.name for p in (before, after) if p.name in task], [before.name])

    def test_first_task_uses_commits_present_at_resume(self):
        before, after = "feat(calc): 新增稅額（#7）", "feat(calc): 新增匯率（#7）"
        self.git("commit", "--allow-empty", "-m", before)
        self.resume()
        self.git("commit", "--allow-empty", "-m", after)
        head = self.git("rev-parse", "HEAD")
        saved = self.git("rev-parse", "HEAD~1")
        task = self.task()
        listed = [subject for subject, sha in ((before, saved), (after, head)) if sha[:7] in task or subject in task]
        self.assertEqual(listed, [before])

    def test_resume_snapshot_stays_fixed_until_next_resume(self):
        draft = self.root / "draft.csv"
        draft.write_text("price\n")
        self.resume()
        first = self.task()
        self.git("add", draft.name)
        self.git("commit", "-m", "feat(csv): 加入價格欄（#7）")
        head = self.git("rev-parse", "HEAD")
        pending = self.root / "export.csv"
        pending.touch()
        repeated = self.task()
        self.assertEqual(first, repeated)
        self.assertNotIn(pending.name, repeated)
        self.resume()
        refreshed = self.task()
        with self.subTest(snapshot="重跑"):
            self.assertTrue(draft.name in repeated, "重跑未保留 draft.csv")
        with self.subTest(snapshot="重新接續"):
            self.assertTrue(pending.name in refreshed, "重新接續缺少 export.csv")
            self.assertTrue(head[:7] in refreshed or "加入價格欄" in refreshed, "缺少新提交")
