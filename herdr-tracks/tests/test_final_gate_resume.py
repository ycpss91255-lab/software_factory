import json
import unittest
from pathlib import Path

import _paths
import test_final_gate_queue as queue


class CrashingForge(queue.GitForge):
    crashed = False

    def reply(self, cmd, env=None):
        if cmd[1:3] == ["pr", "merge"] and not self.crashed:
            self.crashed = True
            raise KeyboardInterrupt
        return super().reply(cmd, env)


class SyncedForge(CrashingForge):
    def advance(self):
        super().advance()
        self.parents = queue.git(self.remote, "show", "-s", "--format=%P", self.head).split()
        self.messages = []
        self.events.clear()
        self.dispatched.clear()

    def __call__(self, cmd, env=None, stdin=None):
        if hasattr(self, "parents") and cmd[1:3] == ["issue", "comment"]:
            self.messages.append(stdin)
        return super().__call__(cmd, env, stdin)

    def reply(self, cmd, env=None):
        if hasattr(self, "parents"):
            if cmd[1] == "api" and cmd[2].endswith("/commits/" + self.head):
                message = queue.git(self.remote, "show", "-s", "--format=%B", self.head)
                return 0, json.dumps(dict(commit=dict(message=message),
                                          parents=[dict(sha=p) for p in self.parents], files=[]))
            if cmd[1] == "api" and cmd[2].endswith("?per_page=1") and "/compare/" in cmd[2]:
                return 0, '{"files":[]}'
            if cmd[1:3] == ["pr", "view"]:
                rc, raw = super().reply(cmd, env)
                return rc, json.dumps(dict(json.loads(raw), commits=[dict(oid=self.head)]))
        return super().reply(cmd, env)


class SnapshotResumeTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.forge = SyncedForge(self.ws)
        self.forge.behind = 0
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, self.forge, patch_id_fn=lambda: "same")
        self.forge.advance()
        self.assertEqual(len(self.forge.parents), 2)
        self.assertNotIn(self.forge.head, queue.git(self.forge.wt, "rev-list", "--all").split())

    def check_stopped(self, reason=None):
        forge = self.forge
        local = queue.git(forge.wt, "rev-parse", "HEAD") if forge.wt.exists() else None
        observed = []
        code, result = queue.execute(self.ws, forge, observed.append, patch_id_fn=lambda: "same")
        self.assertNotEqual(code, 0, result)
        self.assertEqual(observed, [])
        self.assertEqual(forge.dispatched, [])
        self.assertFalse(forge.merged)
        if local is None:
            self.assertFalse(forge.wt.exists())
        else:
            self.assertEqual(queue.git(forge.wt, "rev-parse", "HEAD"), local)
        message = "\n".join(forge.messages)
        self.assertNotIn("RuntimeError", message)
        self.assertRegex(message, "工作樹|快轉|分歧|未提交|取得|抓取|fetch|對齊")
        if reason:
            self.assertRegex(message, reason)

    def align_local(self):
        queue.git(self.forge.wt, "fetch", "origin")
        queue.git(self.forge.wt, "merge", "--ff-only", self.forge.head)
        self.assertEqual(queue.git(self.forge.wt, "rev-parse", "HEAD"), self.forge.head)

    def test_stop_untracked_on_current_head(self):
        self.align_local()
        pending = self.forge.wt / "pending.txt"
        pending.write_text("local")
        self.check_stopped("未提交|未追蹤")
        self.assertEqual(pending.read_text(), "local")

    def test_stop_ahead(self):
        self.align_local()
        saved = self.forge.wt / "saved.txt"
        saved.write_text("local")
        queue.git(self.forge.wt, "add", saved.name)
        queue.git(self.forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                  "commit", "-m", "local")
        self.check_stopped("超前|無法快轉")
        self.assertEqual(saved.read_text(), "local")

    def test_stop_missing_worktree(self):
        saved = self.forge.wt.parent / "saved.txt"
        saved.write_text("local")
        queue.git(Path(self.ws, "src"), "worktree", "remove", self.forge.wt)
        self.check_stopped("無法讀取工作樹|工作樹.*不存在")
        self.assertEqual(saved.read_text(), "local")

    def test_stop_unreachable(self):
        queue.git(self.forge.wt, "remote", "set-url", "origin", str(Path(self.ws, "missing")))
        self.check_stopped()

    def test_stop_dirty(self):
        pending = self.forge.wt / "pending.txt"
        pending.write_text("local")
        queue.git(self.forge.wt, "add", pending.name)
        self.check_stopped()
        self.assertEqual(pending.read_text(), "local")

    def test_stop_diverged(self):
        queue.git(self.forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                  "commit", "--allow-empty", "-m", "local")
        self.check_stopped()

    def test_fetched_merge(self):
        queue.git(self.forge.wt, "fetch", "origin")
        self.test_remote_merge_before_snapshot()

    def test_remote_merge_before_snapshot(self):
        forge = self.forge
        code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, (result, forge.messages))
        self.assertEqual(forge.dispatched, [(forge.head, forge.head)])
        self.assertEqual(forge.reviewed, forge.head)
        self.assertTrue(forge.merged)


class AlignBeforeReviewTest(unittest.TestCase):
    def prepare(self, fetched):
        self.ws = _paths.tmpdir()
        self.forge = SyncedForge(self.ws)
        self.forge.crashed = True
        self.forge.advance()
        self.assertEqual(len(self.forge.parents), 2)
        if fetched:
            queue.git(self.forge.wt, "fetch", "origin")

    def check_aligned(self, fetched):
        self.prepare(fetched)
        forge = self.forge
        seen = []
        code, result = queue.execute(
            self.ws, forge, lambda event: seen.append((event, queue.git(forge.wt, "rev-parse", "HEAD"))))
        self.assertEqual(seen, [("spec", forge.head), ("final", forge.head)], forge.messages)
        self.assertEqual(code, 0, result)
        self.assertTrue(forge.merged)

    def test_review_starts_on_remote_head(self):
        self.check_aligned(False)

    def test_review_starts_on_fetched_head(self):
        self.check_aligned(True)

    def check_no_review(self, reason):
        forge = self.forge
        local = queue.git(forge.wt, "rev-parse", "HEAD")
        seen = []
        code, result = queue.execute(self.ws, forge, seen.append)
        self.assertEqual(seen, [], forge.messages)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(forge.dispatched, [])
        self.assertFalse(forge.merged)
        self.assertEqual(queue.git(forge.wt, "rev-parse", "HEAD"), local)
        message = "\n".join(forge.messages)
        self.assertNotIn("RuntimeError", message)
        self.assertRegex(message, reason)

    def test_dirty_worktree_stops_before_review(self):
        self.prepare(True)
        pending = self.forge.wt / "pending.txt"
        pending.write_text("local")
        queue.git(self.forge.wt, "add", pending.name)
        self.check_no_review("未提交|未送交|乾淨")
        self.assertEqual(pending.read_text(), "local")

    def test_diverged_worktree_stops_before_review(self):
        self.prepare(True)
        queue.git(self.forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                  "commit", "--allow-empty", "-m", "local")
        self.check_no_review("分歧|快轉")

    def test_unreachable_head_stops_before_review(self):
        self.prepare(False)
        queue.git(self.forge.wt, "remote", "set-url", "origin", str(Path(self.ws, "missing")))
        self.check_no_review("取得|抓取|fetch")

    def test_transient_fetch_error_waits_then_resumes(self):
        self.prepare(False)
        forge = self.forge
        queue.git(forge.wt, "remote", "set-url", "origin", "ssh://git@example.invalid/org/repo")
        queue.git(forge.wt, "config", "core.sshCommand",
                  "echo 'ssh: Could not resolve hostname example.invalid: Temporary failure in name resolution' >&2; exit 255;")
        seen = []
        try:
            code, result = queue.execute(self.ws, forge, seen.append)
        except queue.lead_run.Waiting as wait:
            code, result = 4, wait
        self.assertIsInstance(result, queue.lead_run.Waiting, (code, result, forge.messages))
        self.assertEqual(result.reason, "running")
        self.assertEqual(seen, [])
        queue.git(forge.wt, "remote", "set-url", "origin", str(forge.remote))
        code, result = queue.execute(self.ws, forge, seen.append)
        self.assertEqual(code, 0, result)
        self.assertEqual(seen, ["spec", "final"])
        self.assertEqual(forge.dispatched, [(forge.head, forge.head)])


class ResumeTest(unittest.TestCase):
    def test_synced_resume_only_repeats_final_with_real_patch_id(self):
        ws = _paths.tmpdir()
        forge = CrashingForge(ws, file_changes=True)
        forge.behind = 0
        initial = []
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(ws, forge, initial.append, real_patch_id=True)
        self.assertEqual(initial, ["spec", "final"])
        (forge.remote / "base.txt").write_text("upstream\n")
        queue.git(forge.remote, "add", "base.txt")
        queue.git(forge.remote, "commit", "-m", "advance agent")
        forge.behind = 1
        resumed = []
        code, result = queue.execute(ws, forge, resumed.append, real_patch_id=True)
        self.assertEqual(forge.events.count("sync"), 1, forge.events)
        self.assertEqual(resumed, ["final"])
        self.assertEqual(forge.dispatched[-1], (forge.head, forge.head))
        self.assertEqual(code, 0, result)

    def test_remote_synced_resume_only_repeats_final_with_real_patch_id(self):
        ws = _paths.tmpdir()
        forge = CrashingForge(ws, file_changes=True)
        forge.behind = 0
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(ws, forge, real_patch_id=True)
        (forge.remote / "base.txt").write_text("upstream\n")
        queue.git(forge.remote, "add", "base.txt")
        queue.git(forge.remote, "commit", "-m", "advance agent")
        forge.advance()
        resumed = []
        code, result = queue.execute(ws, forge, resumed.append, real_patch_id=True)
        self.assertNotIn("sync", forge.events)
        self.assertEqual(resumed, ["final"])
        self.assertEqual(forge.dispatched[-1], (forge.head, forge.head))
        self.assertEqual(code, 0, result)

    def test_resume_fast_forwards_before_dispatch(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        forge.advance()
        code, result = queue.execute(ws, forge)
        self.assertEqual(forge.dispatched, [(forge.head, forge.head)], result)
        self.assertNotIn("sync", forge.events)
        self.assertEqual(code, 0, result)

    def test_resume_stops_before_dispatch_if_unreachable(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        forge.advance()
        queue.git(forge.wt, "remote", "set-url", "origin", str(Path(ws, "missing")))
        try:
            code, result = queue.execute(ws, forge)
        except queue.lead_run.Waiting as wait:
            code, result = 5, wait.reason
        self.assertFalse([e for e in forge.events if e != "compare"])
        self.assertNotEqual(code, 0, result)

    def test_diverged_worktree_stops_and_keeps_local_commit(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        queue.git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                  "commit", "--allow-empty", "-m", "local")
        local = queue.git(forge.wt, "rev-parse", "HEAD")
        forge.advance()
        try:
            code, result = queue.execute(ws, forge)
        except queue.lead_run.Waiting as wait:
            code, result = 5, wait.reason
        self.assertEqual(queue.git(forge.wt, "rev-parse", "HEAD"), local)
        self.assertFalse([e for e in forge.events if e != "compare"])
        self.assertNotEqual(code, 0, result)

    def test_repeated_final_fast_forwards_before_dispatch(self):
        ws = _paths.tmpdir()
        forge = CrashingForge(ws)
        forge.behind = 0
        reviewed = forge.head
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(forge.dispatched, [(reviewed, reviewed)])
        forge.advance()
        code, result = queue.execute(ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(forge.dispatched, [(reviewed, reviewed), (forge.head, forge.head)], result)
        self.assertEqual(code, 0, result)


class InterruptedForge(queue.Forge):
    def reply(self, cmd, env=None):
        if cmd[1:3] == ["pr", "merge"] and self.interrupt:
            self.channel.send("before-merge")
            self.channel.recv()
        if any("/compare/" in arg for arg in cmd) and not self.interrupt:
            completed = self.predecessor.is_set()
            self.channel.send(("compare", completed))
            if completed and "sync" not in self.events:
                self.behind = 1
        return super().reply(cmd, env)


def run_lead(ws, channel, merged, mode):
    forge = InterruptedForge(7, 12, 0)
    forge.channel = channel
    forge.interrupt = mode == "seed"
    forge.predecessor = merged
    if mode == "reuse":
        forge.head = "b" * 40
    if not forge.interrupt:
        forge.reviewed = forge.head
        channel.send("resume")
    code, result = queue.execute(ws, forge, patch_id_fn=lambda: "a" * 40)
    channel.send((code, result, forge.events))


class ResumeQueueTest(unittest.TestCase):
    setUp = queue.QueueTest.setUp
    receive = queue.QueueTest.receive
    finish = queue.QueueTest.finish

    def launch(self, mode):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=run_lead, args=(self.ws, child, self.merged, mode))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        return proc, channel

    def check_wait(self, mode):
        seed, before = self.launch("seed")
        self.assertEqual(self.receive(before), "before-merge")
        seed.kill()
        seed.join(5)
        _, first = queue.QueueTest.start(self, 8)
        self.assertEqual(self.receive(first), "final")
        _, second = self.launch(mode)
        self.assertEqual(self.receive(second), "resume")
        if second.poll(2):
            self.fail(f"前一個 PR 尚未完成就收到 {second.recv()}")
        first.send("continue")
        self.assertEqual(self.receive(first), "merging")
        self.finish(first)
        event = self.receive(second)
        self.assertEqual(event, ("compare", True))
        while event == ("compare", True):
            event = self.receive(second)
        code, result, events = event
        self.assertIn("sync", events)
        self.assertEqual([e for e in events if e != "compare"][0], "sync", events)
        self.assertEqual(events[-1], "merge", result)
        self.assertEqual(code, 0, result)

    def test_pass_merges_without_new_final_after_predecessor_returns(self):
        seed, before = self.launch("seed")
        self.assertEqual(self.receive(before), "before-merge")
        seed.kill()
        seed.join(5)
        _, first = queue.QueueTest.start(self, 8, "return")
        self.assertEqual(self.receive(first), "final")
        _, second = self.launch("same")
        self.assertEqual(self.receive(second), "resume")
        if second.poll(2):
            self.fail(f"前一個 PR 尚未退回就收到 {second.recv()}")
        first.send("continue")
        self.assertEqual(self.receive(first), "builder")
        event = self.receive(second)
        self.assertEqual(event, ("compare", False))
        while event == ("compare", False):
            event = self.receive(second)
        code, result, events = event
        self.assertEqual([e for e in events if e != "compare"], ["merge"], result)
        self.assertEqual(code, 0, result)

    def test_pass_same_head_waits(self):
        self.check_wait("same")

    def test_pass_previous_round_waits(self):
        self.check_wait("reuse")
