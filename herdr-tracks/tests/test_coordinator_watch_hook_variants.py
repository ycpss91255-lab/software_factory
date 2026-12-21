import unittest

import _paths  # noqa: F401
import test_coordinator_watch_hook as base
from test_coordinator_watch_hook import CLI, WATCH


class WatchHookVariantsTest(unittest.TestCase):
    check_command = base.WatchHookTest.check_command

    def test_rejects_polling_relative_state_after_cd_into_box(self):
        loop = "cd .box && while true; do cat state.json; sleep 30; done"
        for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
            with self.subTest(tool=tool):
                self.assertEqual(self.check_command(tool, loop, **options), 2)

    def test_monitor_rejects_other_self_written_dispatch_watchers(self):
        variants = (
            f"until false; do {CLI} status --refresh --state .box/state.json; sleep 30; done",
            f"watch -n 30 {CLI} status --refresh --state .box/state.json",
            f"{WATCH}; {CLI} status --refresh --state .box/state.json",
            f"{WATCH} && while true; do sleep 30; done",
        )
        self.assertEqual([self.check_command("Monitor", cmd) for cmd in variants], [2, 2, 2, 2])

    def test_background_bash_rejects_variants_but_not_product_watch(self):
        loop = f"until false; do {CLI} status --refresh --state .box/state.json; sleep 30; done"
        codes = [self.check_command("Bash", loop, run_in_background=True),
                 self.check_command("Bash", f"nohup {loop} &"),
                 self.check_command("Bash", WATCH, run_in_background=True)]
        self.assertEqual(codes, [2, 2, 0])


if __name__ == "__main__":
    unittest.main()
