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
