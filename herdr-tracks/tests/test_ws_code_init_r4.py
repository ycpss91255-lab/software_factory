import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init
import guided


class InitCodeBoundary(WsCase):
    def setUp(self):
        super().setUp()
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                rows = {"agents": [{"name": "sf2-i42-builder", "workspace_id": "w2"}],
                        "workspaces": [{"workspace_id": "w2", "label": "other"}]}
                return subprocess.CompletedProcess(argv, 0, json.dumps({"result": rows}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_code_that_only_prefixes_another_code_is_written(self):
        questions = [q for item in init.items() for q in item.questions if q.key == "workspace_code"]
        self.assertEqual(len(questions), 1, "init 缺少工作區代號題目")
        ctx = init.Context(self.ws, self.home, True)
        path = Path(guided.settings_path(self.ws, "workspace_code"))
        with self.assertRaises((ValueError, init.InitError)):
            guided.write_answers(ctx, [(questions[0], "sf2")])
        self.assertFalse(path.exists())
        guided.write_answers(ctx, [(questions[0], "sf")])
        self.assertEqual(json.loads(path.read_text())["value"], "sf")
