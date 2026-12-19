import io
from contextlib import redirect_stdout
from pathlib import Path

from init_helpers import WsCase
from fake_herdr import FakeHerdr
from test_ws_code_names import configure_code
import coordinator


class WorkspaceSweep(WsCase):
    def test_sweep_closes_only_local_issue(self):
        configure_code(self.ws, "sf")
        herdr = FakeHerdr()
        local, pane = herdr.add_tab("i680")
        herdr.add_agent("sf-i680-lead", pane)
        for name in ("base-i680-lead", "sf2-i680-builder", "i680-claude-lead"):
            tab, pane = herdr.add_tab("i680")
            herdr.add_agent(name, pane)
        with redirect_stdout(io.StringIO()):
            rc = coordinator.main(["sweep", "--ws", self.ws, "--state", str(Path(self.tmp, "state.json")),
                                   "--done", "680", "--close"], run=herdr)
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in herdr.calls if c[1] == "close"], [["tab", "close", local]])
