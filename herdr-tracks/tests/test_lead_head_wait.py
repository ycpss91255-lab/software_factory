import subprocess

from test_approve_in_process import ApprovalCase
from test_merge_stale_base import QueryScreens


class MovingHead(QueryScreens):
    def __init__(self):
        super().__init__()
        self.failures = {"compare": 62}
        self.heads = []

    def run(self, argv, **kw):
        if argv[0] == "git" and argv[-2:] == ["rev-parse", "HEAD"] and self.failed:
            return subprocess.CompletedProcess(argv, 0, "b" * 40, "")
        if argv[:2] == ["gh", "api"] and "/compare/" in argv[2]:
            self.heads.append(argv[2].split("...")[-1])
        return super().run(argv, **kw)

    def drive(self, argv):
        return super().drive([arg.removesuffix("-r2") for arg in argv])

    def gh(self, args, env):
        old, new = "a" * 40, "b" * 40
        reply = super().gh([arg.replace(new, old) for arg in args], env)
        return reply.replace(old, new) if self.failed else reply


class HeadWaitTest(ApprovalCase):
    def wait(self, seconds):
        if seconds == 60:
            self.screen.waits.append(seconds)
        super().wait(seconds)

    def test_new_head_gets_full_compare_budget(self):
        tmp = self.scenario({})
        self.screen = MovingHead()
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.heads[:2], ["a" * 40, "b" * 40])
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.waits, [60] * 62)
        self.assertEqual(self.screen.events, [])
        self.assertTrue(self.screen.merged)
