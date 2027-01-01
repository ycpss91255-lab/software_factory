import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from init_helpers import WsCase, state_file
from test_ws_code_names import configure_code
import coordinator


class WorkspaceWatch(WsCase):
    def test_explicit_workspace_or_box_waits_for_local_lead(self):
        configure_code(self.ws, "sf")
        for flag, path in (("--ws", self.ws), ("--box", str(Path(self.ws, ".box")))):
            with self.subTest(flag=flag):
                calls = []

                def run(argv):
                    calls.append(argv)
                    if argv[:2] == ["agent", "wait"]:
                        return 0, json.dumps({"result": {"agent": {"agent_status": "working"}}})
                    return 0, json.dumps({"result": {"agents": [{"name": "sf-i7-lead", "agent_status": "working"}]}})

                state = state_file(self.ws)
                Path(state).unlink(missing_ok=True)
                with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                    try:
                        rc = coordinator.main(["watch", "--issue", "7", "--state", state, flag, path],
                                              run=run, forge=lambda n: None)
                    except SystemExit as exc:
                        self.fail(f"watch 不接受 {flag}（{exc.code}）：{err.getvalue()}")
                self.assertEqual(rc, 0, out.getvalue())
                self.assertEqual([c[2] for c in calls if c[:2] == ["agent", "wait"]], ["sf-i7-lead"])
                self.assertEqual(coordinator.StatusTable.load(state).rows[7]["state"], "進行中")
