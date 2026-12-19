import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init
from test_target_repo import FakeTTY
import guided


class InitCode(WsCase):
    def setUp(self):
        super().setUp()
        self.path = Path(guided.settings_path(self.ws, "workspace_code"))
        self.questions = [q for item in init.items() for q in item.questions if q.key == "workspace_code"]
        self.agents = [{"name": "base-i42-builder", "workspace_id": "w2"}]
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                rows = {"agents": self.agents, "workspaces": [{"workspace_id": "w2", "label": "other"}]}
                return subprocess.CompletedProcess(argv, 0, json.dumps({"result": rows}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_enter_saves_workspace_stem(self):
        items = [it for it in init.items() if any(q.key == "workspace_code" for q in it.questions)]
        guided.session(self.ws, FakeTTY("\ny\n"), io.StringIO(), home=self.home, items=items, env={})
        self.assertTrue(self.path.is_file(), "init 未寫入工作區代號")
        self.assertEqual(json.loads(self.path.read_text())["value"], "demo")

    def test_only_valid_unused_code_is_written(self):
        self.assertEqual(len(self.questions), 1, "init 缺少工作區代號題目")
        ctx = init.Context(self.ws, self.home, True)
        for code in ("", "abcdef", "SF", "-sf", "s.f", "base"):
            with self.subTest(code=code):
                with self.assertRaises((ValueError, init.InitError)):
                    guided.write_answers(ctx, [(self.questions[0], code)])
                self.assertFalse(self.path.exists())
        guided.write_answers(ctx, [(self.questions[0], "sf")])
        self.assertEqual(json.loads(self.path.read_text())["value"], "sf")
