import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init
from test_target_repo import FakeTTY
import guided


class DefaultCode(WsCase):
    def setUp(self):
        super().setUp()
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                rows = {"agents": [], "workspaces": []}
                return subprocess.CompletedProcess(argv, 0, json.dumps({"result": rows}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def accept_default(self, name):
        ws = Path(self.tmp, name)
        ws.mkdir()
        items = [it for it in init.items() if any(q.key == "workspace_code" for q in it.questions)]
        try:
            guided.session(str(ws), FakeTTY("\ny\n"), io.StringIO(), home=self.home, items=items, env={})
        except (EOFError, ValueError, init.InitError) as exc:
            self.fail(f"{name} 按 Enter 未能採用預設代號：{exc}")
        path = Path(guided.settings_path(str(ws), "workspace_code"))
        self.assertTrue(path.is_file(), f"{name} 按 Enter 未寫入代號")
        return json.loads(path.read_text(encoding="utf-8"))["value"]

    def test_default_drops_separators_from_workspace_name(self):
        for name in ("a-b_ws", "a_b_ws"):
            with self.subTest(name=name):
                self.assertRegex(self.accept_default(name), r"\A[a-z0-9]{1,5}\Z")

    def test_default_keeps_leading_digit(self):
        self.assertEqual(self.accept_default("3d_ws"), "3d")
