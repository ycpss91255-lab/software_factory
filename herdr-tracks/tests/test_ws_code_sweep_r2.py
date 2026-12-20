import io
from contextlib import redirect_stdout
from pathlib import Path

from init_helpers import WsCase
from fake_herdr import FakeHerdr
from test_ws_code_names import configure_code
import coordinator
import team_layout


class SharedTabSweep(WsCase):
    def test_sweep_closes_only_local_pane_in_shared_tab(self):
        configure_code(self.ws, "sf")
        herdr = FakeHerdr()
        tab, local = herdr.add_tab("i680")
        table = team_layout.new_table(680, tab, "w1", None, False, 0.5)
        table.update(slots={"builder": local}, column=["builder"])
        team_layout.save_table(Path(self.ws, ".box"), 680, table)
        rc, _ = herdr(["pane", "split", "--pane", local, "--direction", "right"])
        self.assertEqual(rc, 0)
        foreign = "p2"
        herdr.add_agent("sf-i680-builder", local)
        herdr.add_agent("base-i680-builder", foreign)
        rc, _ = herdr(["pane", "split", "--pane", foreign, "--direction", "down"])
        self.assertEqual(rc, 0)
        herdr.add_agent("sf-i680-tester-r2", "p3")
        with redirect_stdout(io.StringIO()):
            rc = coordinator.main(["sweep", "--ws", self.ws, "--state", str(Path(self.tmp, "state.json")),
                                   "--done", "680", "--close"], run=herdr)
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in herdr.calls if c[1] == "close"], [["pane", "close", local]])
