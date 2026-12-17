import os
import signal
import subprocess
import sys
import unittest

from helpers import WsCase

HERE = os.path.dirname(os.path.abspath(__file__))
DEADLINE = 20
CALL = ("import sys; sys.path.insert(0, sys.argv[1]); import helpers; "
        "helpers.run(sys.argv[3:], cwd=sys.argv[2], check=False)")


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rpartition(")")[2].split()[0] != "Z"
    except FileNotFoundError:
        return False


class HelperTimeoutTest(WsCase):
    def setUp(self):
        super().setUp()
        self.pids = os.path.join(self.root, "pids")
        self.addCleanup(self.kill_recorded)

    def recorded(self):
        if not os.path.exists(self.pids):
            return []
        with open(self.pids, encoding="utf-8") as f:
            return [int(line) for line in f.read().split()]

    def kill_recorded(self):
        for pid in self.recorded():
            if alive(pid):
                os.kill(pid, signal.SIGKILL)

    def call(self, *cmd):
        with open(os.path.join(self.root, "err"), "w+", encoding="utf-8") as err:
            p = subprocess.Popen([sys.executable, "-I", "-c", CALL, HERE, self.src, *cmd],
                                 env=dict(os.environ, WT_TEST_TIMEOUT="2", PYTHONDONTWRITEBYTECODE="1"),
                                 stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)
            try:
                p.wait(DEADLINE)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                self.fail(f"{DEADLINE} 秒後仍在等待：{cmd}")
            err.seek(0)
            return p.returncode, err.read()

    def test_push_whose_receiving_end_hangs_fails_and_names_the_command(self):
        hook = os.path.join(self.remote, "hooks", "pre-receive")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w", encoding="utf-8") as f:
            f.write(f"#!/usr/bin/env bash\necho $$ >> '{self.pids}'\nexec sleep 120\n")
        os.chmod(hook, 0o755)
        self.commit(self.src, "MORE", "x")
        rc, err = self.call("git", "push", "-q", "origin", "main")
        self.assertTrue(self.recorded(), "接收端的 hook 沒有執行")
        self.assertNotEqual(rc, 0)
        self.assertIn("逾時", err)
        self.assertIn("'git', 'push', '-q', 'origin', 'main'", err)


if __name__ == "__main__":
    unittest.main()
