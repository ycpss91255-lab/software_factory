import io
import shlex
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import lead_run
import test_dispatch_program as dispatch
from init_helpers import complete_marker, fake_gh_login
from test_lead_restart import FORMAT, ScriptedScreens
from test_lead_run import unknown_quota
from test_session_message import BASE_CFG


def setUpModule():
    fake_gh_login()


class HostTest(dispatch.Env):
    dispatch_program = dispatch.DispatchProgramTest.dispatch_program

    def test_assigned_host_reaches_lead_judgment_task(self):
        home = self.tmp + "/home"
        complete_marker(self.tmp + "/p_ws", home=home)
        unknown_quota(self.tmp + "/p_ws")
        screen = ScriptedScreens([FORMAT])
        screen.repo = f"o/r-{Path(self.tmp).name}"
        config = BASE_CFG % 'code_review="codex"\n[coordinator]\nname="coord-main"\n[workspace]\ndefault_branch="agent"\n'
        import launch_env
        config = config.replace('repo="o/r"', f'repo="{screen.repo}"')
        Path(self.cfg).write_text(launch_env.prepare(self, config, self.tmp + "/p_ws"))
        calls = self.dispatch_program("--no-behavior", test_host="lab-seven")
        command, = [c[-1] for c in calls if c[:2] == ("pane", "run") and "lead_run.py" in c[-1]]
        args = shlex.split(command)
        start = next(i for i, word in enumerate(args) if word.endswith("/lead_run.py"))
        with mock.patch("subprocess.run", side_effect=screen.run) as run, mock.patch("time.sleep"), redirect_stdout(io.StringIO()) as out:
            rc = lead_run.main(args[start + 1:], home=home)
        self.assertEqual(rc, 0, out.getvalue() + "\n".join(screen.comments))
        prompt, = [call.args[0][-1] for call in run.call_args_list if Path(call.args[0][0]).name == "claude"]
        self.assertIn("lab-seven", prompt)
        self.assertIn("lab-seven", command)
