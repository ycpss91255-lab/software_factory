import contextlib
import io
import multiprocessing
from multiprocessing.connection import wait
import os
from pathlib import Path
import re
import signal
import time
import unittest
from unittest.mock import patch

import _paths
import coordinator
import test_final_gate_queue as gate


class Aligned:
    def __init__(self, channel, barrier):
        self.channel = channel
        self.barrier = barrier
        self.recv = channel.recv

    def __reduce__(self):
        return Aligned, (self.channel, self.barrier)

    def send(self, event):
        self.channel.send(event)
        if self.barrier:
            self.barrier.wait(15)
            self.barrier = None


class UnstableMerge(gate.Forge):
    failing = True

    def reply(self, cmd, env=None):
        if not self.failing and cmd[1:3] == ["issue", "view"] and "retry" not in self.events:
            self.events.append("retry")
            self.observe("retry")
        if cmd[1:3] == ["pr", "merge"] and self.failing:
            self.observe("merging")
            self.failing = False
            self.observe("502")
            return 1, "gh: Bad Gateway (HTTP 502)"
        return super().reply(cmd, env)


def retry_worker(ws, n, channel):
    forge = UnstableMerge(n, n + 5, 0)

    def observe(event):
        if event == "final":
            return
        channel.send(event)
        if event not in ("spec", "502"):
            channel.recv()

    def sleep(delay):
        if not forge.failing and "retry" not in forge.events:
            channel.send(("delay", delay))
            time.sleep(0.01)
        else:
            time.sleep(delay)

    forge.observe = forge.on_merge = observe
    with patch.object(gate.lead_run, "time", wraps=time) as clock:
        clock.sleep.side_effect = sleep
        code, result = gate.execute(ws, forge, observe, locked=True)
    channel.send((code, result, forge.events))


def synced_worker(ws, n, channel):
    forge = gate.Forge(n, n + 5, 0)
    forge.advance()
    forge.reviewed = forge.suited = forge.head

    def observe(event):
        if event == "final":
            return
        channel.send(event)
        if event != "spec":
            channel.recv()

    forge.on_merge = observe
    code, result = gate.execute(ws, forge, observe)
    channel.send((code, result, forge.events))


class FinalFIFO(unittest.TestCase):
    setUp = gate.QueueTest.setUp
    start = gate.QueueTest.start
    receive = gate.QueueTest.receive
    finish = gate.QueueTest.finish
    reach = gate.QueueTest.reach
    queued = gate.QueueTest.queued

    def hold(self):
        _, owner = self.start(90)
        self.reach(owner, "merging")
        return owner

    def enqueue(self, n, ws=None):
        proc, channel = self.start(n, ws=ws)
        self.queued(n, ws)
        self.assertFalse(channel.poll(0.35), f"#{n} 提前進入合併")
        return proc, channel

    def restart(self, n, synced=False):
        channel, child = self.context.Pipe()
        target, extra = (synced_worker, ()) if synced else (gate.worker, ("restart", self.merged, self.ws))
        proc = self.context.Process(target=target, args=(self.ws, n, child, *extra))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        deadline = time.monotonic() + 15
        while not re.search(rf"(?m)^(?=.*#{n}\b).*順位 1\b", self.status(n)):
            self.assertLess(time.monotonic(), deadline, f"#{n} 重跑後未回到第一順位")
            time.sleep(0.1)
        while channel.poll(0.35):
            self.assertEqual(self.receive(channel), "spec", f"#{n} 提前進入合併")
        return proc, channel

    def stop(self, proc):
        proc.kill()
        proc.join(5)
        self.assertFalse(proc.is_alive())

    def pause(self, proc):
        os.kill(proc.pid, signal.SIGSTOP)
        os.waitpid(proc.pid, os.WUNTRACED)

    def stop_and_reuse_pid(self, front, n, survivor):
        records = {Path(self.ws, ".box", f"lead-{n}.state.json")}
        proc = Path("/proc", str(front.pid))
        for info in (proc / "fdinfo").iterdir():
            try:
                if "FLOCK" in info.read_text():
                    records.add((proc / "fd" / info.name).readlink())
            except FileNotFoundError:
                continue
        self.stop(front)
        pattern = rb"(?<!\d)" + str(front.pid).encode() + rb"(?!\d)"
        for record in records:
            if record.is_file():
                data = record.read_bytes()
                updated = re.sub(pattern, str(survivor.pid).encode(), data)
                if updated != data:
                    record.write_bytes(updated)

    def status(self, *issues):
        state = str(Path(self.ws, "status.json"))
        box = str(Path(self.ws, ".box"))
        table = coordinator.StatusTable()
        for n in issues:
            table.dispatched(n, 100, box=box)
        table.save(state)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = coordinator.main(["status", "--state", state, "--box", box], now=101)
        self.assertEqual(code, 0, output.getvalue())
        return output.getvalue()

    def check_order(self, owner, queue):
        first = next(iter(queue.values()))
        os.kill(first[0].pid, signal.SIGSTOP)
        try:
            self.finish(owner)
            wait([ch for _, ch in list(queue.values())[1:]], timeout=0.6)
        finally:
            os.kill(first[0].pid, signal.SIGCONT)
        remaining = {ch: n for n, (_, ch) in queue.items()}
        actual = []
        while remaining:
            ready = wait(remaining, timeout=15)
            self.assertTrue(ready, f"等待逾時，已合併 {actual}")
            channel = ready[0]
            self.reach(channel, "merging")
            actual.append(remaining.pop(channel))
            self.finish(channel)
        self.assertEqual(actual, list(queue))

    def test_five_waiters_after_killed_front(self):
        owner = self.hold()
        front, _ = self.enqueue(31)
        queue = {n: self.enqueue(n) for n in (24, 12, 36, 17, 29)}
        self.stop(front)
        self.check_order(owner, queue)

    def test_reused_pid_does_not_keep_dead_front_in_queue(self):
        owner = self.hold()
        front, _ = self.enqueue(71)
        first = self.enqueue(73)
        second = self.enqueue(72)
        for waiter, _ in (first, second):
            self.pause(waiter)
        self.stop_and_reuse_pid(front, 71, second[0])
        os.kill(second[0].pid, signal.SIGCONT)
        self.check_order(owner, {73: first, 72: second})

    def test_waiters_share_queue_across_workspaces(self):
        owner = self.hold()
        queue = {n: self.enqueue(n, ws) for n, ws in ((83, _paths.tmpdir()), (81, None), (82, _paths.tmpdir()))}
        self.check_order(owner, queue)

    def test_simultaneous_arrivals_get_distinct_positions(self):
        owner = self.hold()
        issues = (46, 43, 48, 44, 47, 45)
        barrier = self.context.Barrier(len(issues))
        queue = {}
        for n in issues:
            channel, child = self.context.Pipe()
            proc = self.context.Process(target=gate.worker, args=(
                self.ws, n, Aligned(child, barrier), "pass", self.merged, self.ws))
            proc.start()
            child.close()
            self.addCleanup(channel.close)
            self.addCleanup(proc.join, 5)
            self.addCleanup(proc.kill)
            queue[channel] = n
        for channel in queue:
            self.assertEqual(self.receive(channel), "spec")
        for n in issues:
            self.queued(n)
        self.assertFalse(wait(queue, timeout=0.6), "名額仍被占用就已進入合併")
        report = self.status(90, *issues)
        self.finish(owner)
        order = []
        while queue:
            ready = wait(queue, timeout=15)
            self.assertTrue(ready, f"等待逾時，已合併 {order}")
            self.reach(ready[0], "merging")
            order.append(queue.pop(ready[0]))
            self.finish(ready[0])
        for rank, n in enumerate(order, 1):
            self.assertRegex(report, rf"(?m)^(?=.*#{n}\b).*(?<!\d){rank}(?!\d)")

    def test_same_head_keeps_position(self):
        owner = self.hold()
        original, _ = self.enqueue(41)
        later = self.enqueue(42)
        self.stop(original)
        restarted = self.restart(41)
        self.check_order(owner, {41: restarted, 42: later})

    def test_same_head_keeps_position_after_killed_owner(self):
        original, active = self.start(53, "sync")
        self.assertEqual(self.receive(active), "sync")
        _, successor = self.enqueue(54)
        later = self.enqueue(55)
        self.stop(original)
        self.reach(successor, "merging")
        restarted = self.restart(53)
        self.check_order(successor, {53: restarted, 55: later})

    def test_synced_head_restart_keeps_position(self):
        original, active = self.start(65, "sync")
        self.assertEqual(self.receive(active), "sync")
        _, successor = self.enqueue(66)
        later = self.enqueue(67)
        active.send("continue")
        self.assertEqual(self.receive(active), "spec")
        self.assertEqual(self.receive(active), "merging")
        self.stop(original)
        self.reach(successor, "merging")
        restarted = self.restart(65, synced=True)
        self.check_order(successor, {65: restarted, 67: later})

    def test_same_head_keeps_position_after_temporary_merge_error(self):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=retry_worker, args=(self.ws, 56, child))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        self.assertEqual(self.receive(channel), "spec")
        self.assertEqual(self.receive(channel), "merging")
        _, successor = self.enqueue(57)
        later = self.enqueue(58)
        channel.send("continue")
        self.assertEqual(self.receive(channel), "502")
        self.reach(successor, "merging")
        self.assertEqual(self.receive(channel), ("delay", 60))
        self.assertTrue(channel.poll(90), "#56 未重試")
        self.assertEqual(channel.recv(), "retry")
        channel.send("continue")
        self.assertFalse(channel.poll(0.35), "#56 提前取得名額")
        self.check_order(successor, {56: (proc, channel), 58: later})

    def test_fixed_return_joins_tail(self):
        _, returned = self.start(51, "return")
        self.reach(returned, "builder")
        owner = self.hold()
        first, earlier = self.enqueue(52)
        returned.send("continue")
        self.assertEqual(self.receive(returned), "spec")
        self.queued(51)
        self.assertFalse(returned.poll(0.35))
        os.kill(first.pid, signal.SIGSTOP)
        try:
            self.finish(owner)
            premature = returned.poll(0.6)
        finally:
            os.kill(first.pid, signal.SIGCONT)
        self.assertFalse(premature, "修正後的 PR 超過已排隊的 #52")
        self.reach(earlier, "merging")
        self.finish(earlier)
        self.reach(returned, "merging")

    def test_status_skips_dead_front_with_reused_pid(self):
        self.hold()
        front, _ = self.enqueue(64)
        survivor, _ = self.enqueue(63)
        self.pause(survivor)
        self.stop_and_reuse_pid(front, 64, survivor)
        self.assertRegex(self.status(90, 64, 63), r"(?m)^(?=.*#63\b).*(?<!\d)1(?!\d)")

    def test_status_shows_positions_and_active_pr(self):
        import contextlib
        import io
        from pathlib import Path
        import coordinator

        self.hold()
        front, _ = self.enqueue(62)
        self.enqueue(61)
        state = str(Path(self.ws, "status.json"))
        box = str(Path(self.ws, ".box"))
        table = coordinator.StatusTable()
        for n in (90, 62, 61):
            table.dispatched(n, 100, box=box)
        table.save(state)

        def status():
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = coordinator.main(["status", "--state", state, "--box", box], now=101)
            self.assertEqual(code, 0, output.getvalue())
            return output.getvalue()

        report = status()
        self.assertRegex(report, r"(?i)PR\s*#?95\b")
        for n, rank in ((62, 1), (61, 2)):
            self.assertRegex(report, rf"(?m)^(?=.*#{n}\b).*(?<!\d){rank}(?!\d)")
        self.stop(front)
        self.assertRegex(status(), r"(?m)^(?=.*#61\b).*(?<!\d)1(?!\d)")
