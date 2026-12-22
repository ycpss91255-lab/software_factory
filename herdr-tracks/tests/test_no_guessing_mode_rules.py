import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
from test_body_lint import body_lint
from test_handoff import blk, handoff


class ModeEvidenceTest(unittest.TestCase):
    def test_each_mode_applies_every_evidence_rule(self):
        opening = "結論：退回 https://github.com/o/r/issues/708\n"

        def block(field, item):
            return handoff.render(opening, blk(**{field: [item]}))

        cases = (
            ("推測字眼", opening + "- 未驗證：可能缺檔 demo.py:7", opening + "- 可能缺檔 demo.py:7"),
            ("未驗證的決定", opening + "決定：退回 demo.py:7", opening + "決定：未驗證，退回 demo.py:7"),
            ("decisions 缺根據", block("decisions", "退回 demo.py:7"), block("decisions", "退回，見上面")),
            ("decisions 未驗證", block("decisions", "退回 demo.py:7"), block("decisions", "未驗證：退回 demo.py:7")),
            ("blockers 缺根據", block("blockers", "缺檔 demo.py:7"), block("blockers", "缺檔，見上面")),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comment.md"
            for mode in ("handoff", "review", "decision"):
                for rule, good, bad in cases:
                    for body, expected in ((good, 0), (bad, 1)):
                        with self.subTest(mode=mode, rule=rule, expected=expected):
                            path.write_text(body, encoding="utf-8")
                            result = subprocess.run(
                                [sys.executable, "-I", body_lint.__file__, mode, path],
                                capture_output=True, text=True, timeout=30,
                            )
                            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
