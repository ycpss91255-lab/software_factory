"""sed -i／perl -i 改檔一律拒絕（#303）：Pilot 7 的 builder 以 sed -i 改原始碼並串接測試，被判未涵蓋而上報。
政策改判拒絕（不是上報），理由在 approvals 截短的 120 字內指向 CLI 內建的編輯功能（codex 為 apply_patch）與政策檔；
各種寫法（-i.bak、-Ei、--in-place、-e … -i、路徑、env／xargs 前綴、find -exec、perl -pi／-0pi、; && 串接、bash -c 包裝）都拒絕，
只提到這些字的搜尋與訊息、唯讀的 sed -n 不被誤擋。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, os.path.dirname(__file__))
import approvals  # noqa: E402
import policy  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402

WT = "/w/demo_ws/worktree/303/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
PILOT = ("sed -i 's/uncovered/deny/' herdr-tracks/hooks/policy_guard.py && "
         "python3 -I -m unittest discover -s herdr-tracks/tests > /tmp/x.log 2>&1")
DENIED = [
    "sed -i 's/a/b/' herdr-tracks/use/a.py",
    "sed -i.bak 's/a/b/' a.py",
    "sed -Ei 's/a+/b/' a.py",
    "sed -n -i '1p' a.py",
    "sed --in-place 's/a/b/' a.py",
    "sed --in-place=.bak 's/a/b/' a.py",
    "sed -e 's/a/b/' -i a.py",
    "/usr/bin/sed -i 's/a/b/' a.py",
    "gsed -i 's/a/b/' a.py",
    "env LC_ALL=C sed -i 's/a/b/' a.py",
    "LC_ALL=C sed -i 's/a/b/' a.py",
    "git ls-files '*.py' | xargs sed -i 's/a/b/'",
    "find . -name '*.py' -exec sed -i 's/a/b/' {} +",
    "perl -pi -e 's/a/b/' a.py",
    "perl -i -pe 's/a/b/' a.py",
    "perl -i.bak -pe 's/a/b/' a.py",
    "perl -0pi -e 's/a/b/' a.py",
    "git status; sed -i 's/a/b/' a.py",
    "bash -lc \"sed -i 's/a/b/' a.py\"",
    PILOT,
]
NOT_DENIED = [   # 只是提到這些字、或唯讀的 sed／perl
    "grep -n 'sed -i' herdr-tracks/skills/tdd-workflow/references/rules.md",
    "git log --oneline --grep 'sed -i'",
    "sed -n '1,20p' a.py",
    "sed 's/a/b/' a.py",
    "perl -ne 'print if /x/' a.py",
]


class InPlaceEditTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_in_place_edits_denied_for_editing_roles_with_hint_first(self):
        for role in ("builder", "lead", "tester"):
            for cmd in DENIED:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny", why)
                    head = approvals._mask(why)
                    self.assertIn("apply_patch", head)
                    self.assertIn("policy.default.toml", head)

    def test_mentions_and_read_only_not_denied(self):
        for cmd in NOT_DENIED:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.d(cmd)[0], "deny")
        self.assertEqual(self.d('git commit -m "docs: 不用 sed -i 改檔（#303）"', "lead")[0], "allow")

    def test_pilot_line_rejected_by_approvals_not_escalated(self):
        h = FakeHerdr(CODEX_SCREEN.format(cmd=PILOT))
        res = approvals.handle(self.pol, "builder", "codex", "i7-codex-builder", CTX, WT, h, None)
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertIn("apply_patch", res["basis"])


if __name__ == "__main__":
    unittest.main()
