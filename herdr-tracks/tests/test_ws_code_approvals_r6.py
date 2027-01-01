from pathlib import Path

from init_helpers import WsCase
from test_approvals import CODEX_SCREEN, FakeHerdr
from test_ws_code_names import configure_code
import approvals
import policy


class ApprovalWithoutTable(WsCase):
    def test_no_table_never_sends_keys_by_name(self):
        configure_code(self.ws, "sf")
        box = str(Path(self.ws, ".box"))
        ctx = dict(ws=self.ws, box=box, issue="7", worktree=self.ws)
        screen = FakeHerdr(CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests -p test_a.py"))

        def herdr(*args):
            if args[:2] == ("agent", "list"):
                row = dict(name="sf-i7-builder", pane_id="p2", tab_id="t1", workspace_id="w1")
                return {"result": {"agents": [row]}}
            return screen(*args)

        approvals.handle(policy.load(), "builder", "codex", "sf-i7-builder", ctx,
                         self.ws, herdr, str(Path(box, "audit.jsonl")))
        self.assertEqual(screen.keys(), [])
