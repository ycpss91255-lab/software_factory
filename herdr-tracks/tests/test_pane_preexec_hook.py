import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_pane_bg_hooks as hooks
from test_shell_ready import SlowShellHerdr
from test_start_pane_busy import BUSY, NewPaneHerdr, dispatch_lead, start_lead, start_worker

PREEXEC = """
function gh; echo dummy; end
function fish_prompt; echo -n READY; end
function note_start --on-event fish_preexec
    echo start >> $trace
    sleep 0.05 &
    disown
end
"""


def commands(start):
    fake = NewPaneHerdr([BUSY])
    start(fake)
    return [line for _, line in fake.typed]


@unittest.skipUnless(shutil.which("fish"), "未安裝 fish，無法驗證互動事件")
@unittest.skipUnless(sys.platform.startswith("linux"), "需要 Linux /proc 觀察殭屍程序")
class PreexecHookTest(unittest.TestCase):
    shell = hooks.FishHooksTest.shell
    zombie = staticmethod(hooks.FishHooksTest.zombie)

    def test_background_preexec_hook_leaves_no_zombie_when_ready(self):
        for name, start in (("worker", start_worker), ("launch", start_lead), ("dispatch", dispatch_lead)):
            with self.subTest(start=name), tempfile.TemporaryDirectory() as home, \
                    mock.patch.object(hooks, "HOOKS", PREEXEC):
                trace = Path(home, "events")
                send = self.shell(home, trace)
                self.assertTrue(send("echo warm''up", "warmup"))
                self.assertEqual(trace.read_text().split(), ["start"])
                samples = [send(line, SlowShellHerdr.printed(line)) for line in commands(start)]
                self.assertEqual(samples, [[] for _ in samples])


if __name__ == "__main__":
    unittest.main()
