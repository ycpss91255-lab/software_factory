import multiprocessing
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import _paths
import final_queue
import round_restart
import test_final_gate_queue as queue


def worker(ws, n, channel, merged, behind, verdict):
    forge = queue.Forge(n, n + 5, behind)
    forge.predecessor = merged if n == 7 else None
    forge.completed = merged if n == 8 else None

    def observe(event):
        if event in ("final", "merging", "builder"):
            channel.send(event)
            channel.recv()

    forge.on_merge = observe
    options = {} if behind else dict(patch_id_fn=lambda: "same")
    code, result = queue.execute(ws, forge, observe, verdict, **options)
    channel.send((code, result, [e for e in forge.events if e != "compare"]))


class ParallelMergeTest(unittest.TestCase):
    queued = queue.QueueTest.queued

    def setUp(self):
        self.ws = _paths.tmpdir()
        self.context = multiprocessing.get_context("spawn")
        self.merged = self.context.Event()

    def start(self, n, behind=0, verdict=queue.FINAL_PASS):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=worker, args=(self.ws, n, child, self.merged, behind, verdict))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        return channel

    def reach(self, channel, expected, message=None):
        self.assertTrue(channel.poll(10), message or f"等不到 {expected}")
        self.assertEqual(channel.recv(), expected, message)

    def finish(self, channel):
        channel.send("continue")
        self.assertTrue(channel.poll(10), "合併後沒有結束")
        code, result, events = channel.recv()
        self.assertEqual(code, 0, result)
        return events

    def test_overlapping_reviews_merge_one_at_a_time(self):
        first = self.start(8)
        self.reach(first, "final")
        second = self.start(7)
        self.reach(second, "final", "第一個 PR 審查中，第二個 PR 沒有啟動最後審查")
        first.send("continue")
        self.reach(first, "merging")
        second.send("continue")
        self.queued(7)
        self.assertFalse(second.poll(1), "第一個 PR 尚未合併，第二個 PR 就進入合併")
        self.assertEqual(self.finish(first), ["suite-a", "final-a", "merge"])
        self.reach(second, "merging")
        self.assertEqual(self.finish(second), ["suite-a", "final-a", "sync", "suite-b", "merge"])

    def test_rejection_after_sync_releases_queue(self):
        first = self.start(8, behind=1, verdict=(queue.FINAL_PASS, queue.FINAL_FIXES, queue.FINAL_PASS))
        self.reach(first, "final")
        first.send("continue")
        self.reach(first, "final", "同步後差異改變，沒有重新審查")
        first.send("continue")
        self.reach(first, "builder")
        second = self.start(7)
        self.reach(second, "final")
        second.send("continue")
        self.reach(second, "merging", "退回的 PR 仍占用順位")
        self.assertEqual(self.finish(second), ["suite-a", "final-a", "merge"])


class FailingForge(queue.Forge):
    def reply(self, cmd, env=None):
        rc, out = super().reply(cmd, env)
        if "suite-b" in self.events and self.head == "b" * 40 and any("/statuses" in a for a in cmd):
            out = out.replace('"success"', '"failure"').replace("exit 0", "exit 1")
        return rc, out


class StoppingForge(queue.Forge):
    stopping = True

    def reply(self, cmd, env=None):
        if self.stopping and any("/compare/" in a for a in cmd):
            raise KeyboardInterrupt
        return super().reply(cmd, env)


class ReusedReviewTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()

    def events(self, forge):
        return [e for e in forge.events if e != "compare"]

    def test_same_diff_merges_with_original_review_after_new_suite(self):
        forge = queue.Forge(7, 12, 1)
        code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(self.events(forge), ["suite-a", "final-a", "sync", "suite-b", "merge"], result)
        self.assertEqual(code, 0, result)

    def test_running_review_after_sync_yields_slot_on_timeout(self):
        config = Path(self.ws, "config.toml")
        config.write_text("[forge]\nfinal_timeout_s = 1\n")
        forge = queue.Forge(7, 12, 1)
        create = queue.lead_run.Runner
        keys, owners, merging = [], [], []

        def observe(event):
            if event == "final" and "sync" in forge.events and not owners:
                state = round_restart.read_state(str(Path(self.ws, ".box")), 7)
                keys.append(state["active_final"]["key"])
                forge.running = True
            if event == "running":
                owners.append(final_queue.owner(keys[0]))
                forge.running = owners[-1] is not None and len(owners) < 50
                time.sleep(0.1)
            if event == "merging":
                merging.append(final_queue.owner(keys[0]))

        def runner(*args, **kwargs):
            return create(*args, config=str(config), **kwargs)

        forge.on_merge = observe
        with patch.object(queue.lead_run, "Runner", runner):
            code, result = queue.execute(self.ws, forge, observe)
        self.assertEqual(owners[0], 12)
        self.assertIsNone(owners[-1], "審查執行中逾時，仍占用順位")
        self.assertEqual(merging, [12], "逾時後沒有重新取得順位就合併")
        self.assertEqual(code, 0, result)

    def test_failed_suite_on_synced_head_blocks_merge(self):
        forge = FailingForge(7, 12, 1)

        def stop(event):
            if event == "builder":
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, forge, stop, patch_id_fn=lambda: "same")
        self.assertEqual(self.events(forge), ["suite-a", "final-a", "sync", "suite-b", "builder"])

    def test_diff_changed_before_merge_rejects_reused_review(self):
        forge = queue.Forge(7, 12, 1)
        _, result = queue.execute(
            self.ws, forge, patch_id_fn=lambda: "changed" if "suite-b" in forge.events else "same")
        events = self.events(forge)
        self.assertEqual(events[:4], ["suite-a", "final-a", "sync", "suite-b"], result)
        if forge.merged:
            self.assertIn("final-b", events[:events.index("merge")], "差異已改變，卻以原審查結果合併")

    def test_restart_with_changed_diff_reviews_same_head_again(self):
        forge = StoppingForge(7, 12, 0)
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, forge, patch_id_fn=lambda: "before")
        self.assertEqual(self.events(forge), ["suite-a", "final-a"])
        forge.stopping = False
        code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: "after")
        self.assertEqual(self.events(forge), ["suite-a", "final-a", "final-a", "merge"], result)
        self.assertEqual(code, 0, result)
