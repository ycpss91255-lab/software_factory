from pathlib import Path

from init_helpers import WsCase
from test_approvals import CODEX_SCREEN, FakeHerdr
from test_ws_code_names import configure_code
import approvals
import policy
import team_layout


class ApprovalTargets(WsCase):
    def test_only_recorded_builder_receives_keys(self):
        configure_code(self.ws, "sf")
        box = str(Path(self.ws, ".box"))
        table = team_layout.new_table(7, "t1", "w1", None, False, 0.5)
        table.update(slots={"lead": "p1", "builder": "p2"}, column=["builder"])
        team_layout.save_table(box, 7, table)
        ctx = dict(ws=self.ws, box=box, issue="7", worktree=self.ws)
        for tab, pane in (("t1", "p2"), ("t1", "p3"), ("t2", "p9")):
            with self.subTest(tab=tab, pane=pane):
                screen = FakeHerdr(CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests -p test_a.py"))

                def herdr(*args):
                    if args[:2] == ("agent", "list"):
                        row = dict(name="sf-i7-builder", pane_id=pane, tab_id=tab, workspace_id="w1")
                        return {"result": {"agents": [row]}}
                    return screen(*args)

                approvals.handle(policy.load(), "builder", "codex", "sf-i7-builder", ctx,
                                 self.ws, herdr, str(Path(box, "audit.jsonl")))
                self.assertEqual(screen.keys(), [("p2", "y")] if pane == "p2" else [])
                self.assertFalse([c for c in screen.calls if c[0] == "pane" and c[2] != "p2"])
