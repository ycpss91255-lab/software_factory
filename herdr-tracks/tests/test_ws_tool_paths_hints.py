import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
sys.path.insert(0, HERE)
import body_lint  # noqa: E402
import merge_base  # noqa: E402
import policy  # noqa: E402
import roles  # noqa: E402
import sandbox  # noqa: E402
from test_ws_tool_paths import install, scripts  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-254-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws",
       "issue": "254", "herdr_ids": ["w4:tH", "w4:pA"]}


class HintScriptsExistTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        install(self.ws)

    def hints(self):
        close = policy.decide_command(policy.load(), "builder", "herdr tab close w4:tH", CTX, CTX["worktree"])[1]
        return {"roles.INIT_COMMAND": roles.INIT_COMMAND,
                "sandbox.INIT_CMD": sandbox.INIT_CMD.format(ws=self.ws),
                "body_lint.MISSING_WARNING": body_lint.MISSING_WARNING,
                "body_lint.legacy_config_problem": body_lint.legacy_config_problem({"gates": {"issue_lint_since": 1}}),
                "policy.herdr_close": close,
                "merge_base.USAGE": merge_base.USAGE}

    def test_every_script_in_the_hints_exists_from_ws(self):
        for name, text in self.hints().items():
            found = scripts(text)
            with self.subTest(hint=name):
                self.assertTrue(found, text)
            for s in found:
                with self.subTest(hint=name, script=s):
                    self.assertTrue(os.path.isfile(os.path.join(self.ws, s)), f"{s} 從 {self.ws} 找不到")


if __name__ == "__main__":
    unittest.main()
