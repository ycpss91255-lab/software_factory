import json

import _paths  # noqa: F401
from init_helpers import WsCase, complete_marker
import test_use_check_cli as cli


class DirectoryConfig(WsCase):
    def setUp(self):
        super().setUp()
        complete_marker(self.ws)

    def check_config(self, value):
        extra = f"[test]\nnot_tests = {json.dumps(value)}\n"
        cfg, env = cli.CliTest.chain_config(self, extra)
        rc, out, _ = cli.CliTest.run_cli(self, "--ws", self.ws, "--config", cfg, env=env)
        return rc, json.loads(out)

    def test_reports_effective_directories(self):
        paths = ["script/test/", "tools/tests/"]
        rc, result = self.check_config(paths)
        self.assertEqual(rc, 0, result)
        for path in paths:
            self.assertIn(path, json.dumps(result))

    def test_rejects_invalid_directories(self):
        for value in ("script/test/", [1], [""], ["."], ["./"], ["/test/"], ["script/test"],
                      ["script/test/", "../tests/"], ["a/../b/"], ["*/"], ["a?/"], ["[ab]/"]):
            with self.subTest(value=value):
                rc, result = self.check_config(value)
                self.assertEqual(rc, 6, result)
                self.assertFalse(result["ok"])
                self.assertIn("not_tests", " ".join(result["problems"] + [result["hint"]]))
