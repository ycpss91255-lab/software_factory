import difflib
import unittest

from test_gates import G, pr, pr_gates
from test_lead_run import GOOD_BODY
from test_policy_record import decision


POLICY = "herdr-tracks/policy.default.toml"
RECORD = decision("d1", "同意修改政策檔 policy.default.toml")
TEST = "herdr-tracks/tests/test_lead_whitelist_policy.py"
FIRST = """[lead_whitelist.stash_builder]
script = "lead_decision.py"
checks = ["scope", "no_push"]
"""
SECOND = """[lead_whitelist.strengthen_tests]
script = "lead_decision.py"
checks = ["scope", "assertions"]
"""
BASE = FIRST + SECOND
RELAXED = BASE.replace(', "no_push"', "")
STRICT = BASE.replace('"scope"', '"scope", "gates"')
APPROVAL = f"stash_builder 移除 no_push（{G}）\n使用者核准：https://github.com/o/r/issues/7#issuecomment-123"


def snapshot(*changes):
    files = []
    diff = ""
    sources = {}
    for path, old, new in changes:
        lines = list(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                          "a/" + path, "b/" + path, n=100))
        files.append(dict(path=path, additions=sum(s.startswith("+") for s in lines[2:]),
                          deletions=sum(s.startswith("-") for s in lines[2:])))
        diff += f"diff --git a/{path} b/{path}\n" + "".join(lines)
        if new:
            sources[path] = new
    data = pr(files=files)
    data["issue_decisions"] = [RECORD]
    data["commits"][-1]["files"] = files
    return dict(data, diff=diff, sources=sources, head_sha=G, repo="o/r", baseRefName="agent")


class WhitelistGateTest(unittest.TestCase):
    def check(self, data, blocked):
        cfg = dict(decision_authors=["owner", "lead"])
        if len(data["commits"]) == 1:
            cfg["test_writer_accounts"] = ["tw"]
        results = pr_gates.evaluate(data, cfg)
        failures = [g for g in results if g["level"] == "gate" and g["status"] == "fail"]
        self.assertEqual(pr_gates.exit_code(results), int(blocked), failures)
        if blocked:
            self.assertRegex(pr_gates.render(failures), "白名單|核准|whitelist")

    def test_policy_requires_approval_only_when_relaxed_or_unknown(self):
        for name, new, blocked in [
            ("新增", BASE + FIRST.replace("stash_builder", "another"), True),
            ("移除檢查", RELAXED, True),
            ("換腳本", BASE.replace("lead_decision.py", "other.py"), True),
            ("解析失敗", BASE + "[", True),
            ("無法判斷", BASE.replace('["scope", "no_push"]', '42'), True),
            ("刪除類別", SECOND, False),
            ("增加檢查", STRICT, False),
            ("註解排版與順序", "# policy\n" + SECOND + FIRST.replace(
                '"scope", "no_push"', '"no_push",  "scope"'), False),
            ("其他區段", BASE + "[paths]\nwrite = []\n", False),
            ("混合", RELAXED.replace('"assertions"', '"assertions", "skip"'), True),
            ("改名", BASE.replace("stash_builder", "stash_build"), True),
            ("相近名稱", BASE.replace("no_push", "no_pushes"), True),
        ]:
            with self.subTest(name=name):
                self.check(snapshot((POLICY, BASE, new)), blocked)
        with self.subTest(name="讀不到"):
            data = snapshot((POLICY, BASE, RELAXED))
            self.check(dict(data, diff="", sources={}), True)
        with self.subTest(name="搬移"):
            self.check(snapshot((POLICY, BASE, ""), ("herdr-tracks/other.toml", "", BASE)), True)

    def test_existing_test_protection_and_script_fix(self):
        old = "def test_policy():\n    assert allowed('stash_builder') is False\n"
        with self.subTest(name="腳本修正"):
            self.check(snapshot(("herdr-tracks/use/lead_decision.py", "limit = 0\n", "limit = 1\n")), False)
        for new in ("", old.replace(" is False", " is not None"), old.replace("stash_builder", "other")):
            with self.subTest(new=new):
                data = snapshot((TEST, old, new))
                data["commits"] = [dict(data["commits"][-1], subject="test(x): premise — 調整前提（#7）",
                                        author_email="tw@users.noreply.github.com", body="原因：調整測試資料")]
                self.check(dict(data, body=GOOD_BODY), True)

    def test_approval_does_not_cover_further_relaxation(self):
        for new, blocked in [(RELAXED, False), (RELAXED.replace(', "assertions"', ""), True)]:
            with self.subTest(new=new):
                data = snapshot((POLICY, BASE, new))
                data["comments"] = [dict(author="lead", body=APPROVAL)]
                if blocked:
                    data["head_sha"] = "c" * 40
                self.check(data, blocked)
