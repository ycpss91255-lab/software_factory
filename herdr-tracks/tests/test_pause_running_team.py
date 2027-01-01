import fcntl
import unittest
from pathlib import Path

import _paths  # noqa: F401
import test_idle_team
from test_lead_run import make
from test_red_by_tester_chain import CHAIN, chain_drive, names


def setUpModule():
    test_idle_team.setUpModule()


class PauseRunningTeam(unittest.TestCase):
    def test_resume_continues_with_second_writer(self):
        team = test_idle_team.IdleTeam()
        team.setUp()
        self.addCleanup(team.tearDown)
        box = Path(team.box)
        (box / "lead-7.state.json").write_text("{}")
        drive = chain_drive()
        first = "i7-codex-test-writer"

        def dispatch(argv):
            result = drive(argv)
            if names(drive) == [first]:
                team.pause()
            return result

        def run():
            runner, _, _ = make(str(Path(team.ws).parent), box=team.box, resolved=CHAIN, drive=dispatch)
            runner.config = team.config
            with (box / "lead-7.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                return runner.verify(7)

        run()
        with self.subTest(stage="pause"):
            self.assertEqual(names(drive), [first])
        before_resume = len(drive.calls)
        team.cli("resume", "--issue", "7")
        self.assertEqual([launch[4] for launch in team.launched], [team.command])
        result = run()
        self.assertEqual(result["review"], "pass")
        with self.subTest(stage="resume"):
            self.assertEqual(names(drive).count(first), 1)
            self.assertEqual(names(drive)[before_resume:before_resume + 2],
                             ["i7-claude-test-writer-r2", "i7-codex-builder"])
