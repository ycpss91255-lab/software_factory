import fcntl
from pathlib import Path

import test_dispatch_program as dispatch
from init_helpers import fake_gh_login


def setUpModule():
    fake_gh_login()


class ProgramResumedTest(dispatch.Env):
    dispatch_program = dispatch.DispatchProgramTest.dispatch_program

    def refresh(self):
        rc, out = dispatch.cli(["status", "--refresh", "--state", self.state, "--ws", self.tmp + "/p_ws"],
                               run=lambda argv: (0, '{"result": {"agents": []}}'),
                               forge=lambda *a, **kw: {"kind": None})
        self.assertEqual(rc, 0, out)
        return out

    def test_program_restarted_after_abnormal_status_is_in_progress_again(self):
        self.dispatch_program()
        lock = Path(self.tmp, "p_ws", ".box", "lead-7.lock")
        lock.touch()
        self.assertIn("疑似異常", self.refresh())
        with lock.open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn("| #7 | 進行中 |", self.refresh())
        self.assertIn("| #7 | 疑似異常 |", self.refresh())
