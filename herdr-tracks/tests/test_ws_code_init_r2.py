import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init
import guided


class InitCodeLimit(WsCase):
    def setUp(self):
        super().setUp()
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                rows = {"agents": [], "workspaces": []}
                return subprocess.CompletedProcess(argv, 0, json.dumps({"result": rows}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_five_character_code_is_written(self):
        questions = [q for item in init.items() for q in item.questions if q.key == "workspace_code"]
        self.assertEqual(len(questions), 1, "init 缺少工作區代號題目")
        guided.write_answers(init.Context(self.ws, self.home, True), [(questions[0], "abcde")])
        path = Path(guided.settings_path(self.ws, "workspace_code"))
        self.assertEqual(json.loads(path.read_text())["value"], "abcde")
