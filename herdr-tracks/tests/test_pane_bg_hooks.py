import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_shell_ready import SlowShellHerdr, drive_args, run_ensure
from test_start_pane_busy import BUSY, BusyHerdr, dispatch


HOOKS = """
function gh; echo dummy; end
function fish_prompt; echo -n READY; end
function before_custom --on-event fish_preexec; echo before >> $trace; end
function after_custom --on-event fish_postexec; echo after >> $trace; end
function record_async --on-event fish_postexec
    echo async >> $trace
    sleep 0.05 &
    disown
end
"""


def commands(worker):
    fake = BusyHerdr([BUSY])
    if worker:
        run_ensure(fake, drive_args(cwd="."))
    else:
        dispatch(fake)
    return [line for _, line in fake.typed]


@unittest.skipUnless(shutil.which("fish"), "未安裝 fish，無法驗證互動事件")
@unittest.skipUnless(sys.platform.startswith("linux"), "需要 Linux /proc 觀察殭屍程序")
class FishHooksTest(unittest.TestCase):
    def shell(self, home, trace):
        import pty
        pid, fd = pty.fork()
        if not pid:
            os.execvpe("fish", ["fish", "-N", "-i", "-C", HOOKS],
                       dict(HOME=home, PATH=os.environ["PATH"], TERM="dumb", trace=str(trace)))
        self.addCleanup(os.waitpid, pid, 0)
        self.addCleanup(os.close, fd)

        def send(line="", marker="READY"):
            if line:
                os.write(fd, (line + "\n").encode())
            output = b""
            end = time.monotonic() + 5
            while marker.encode() not in output:
                self.assertTrue(select.select([fd], [], [], max(0, end - time.monotonic()))[0], output)
                output += os.read(fd, 8192)
            time.sleep(0.15)
            children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
            return [child for child in children if self.zombie(child)]

        send()
        return send

    @staticmethod
    def zombie(child):
        try:
            return Path(f"/proc/{child}/stat").read_text().split()[2] == "Z"
        except FileNotFoundError:
            return False

    def test_init_disables_only_this_sessions_hooks(self):
        for worker in (True, False):
            with self.subTest(worker=worker), tempfile.TemporaryDirectory() as home:
                trace = Path(home, "events")
                other_trace = Path(home, "other")
                send = self.shell(home, trace)
                other = self.shell(home, other_trace)
                self.assertTrue(send("echo warm''up", "warmup"))
                self.assertCountEqual(trace.read_text().split(), ["before", "after", "async"])
                trace.write_text("")
                samples = [send(line, SlowShellHerdr.printed(line)) for line in commands(worker)]
                events = trace.read_text().split()
                trace.write_text("")
                for i in range(5):
                    samples.append(send(f"printf 'probe%s\\n' {i}", f"probe{i}"))
                other("echo con''trol", "control")
                self.assertCountEqual(other_trace.read_text().split(), ["before", "after", "async"])
                self.assertEqual(samples, [[] for _ in samples])
                self.assertIn(events, ([], ["before"]))
                self.assertEqual(trace.read_text(), "")


class BashTest(unittest.TestCase):
    def test_bash_runs_initialization_without_errors(self):
        for line in commands(True) + commands(False):
            result = subprocess.run(["bash", "-c", "gh() { echo dummy; }; " + line],
                                    env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, SlowShellHerdr.printed(line) + "\n", ""))
