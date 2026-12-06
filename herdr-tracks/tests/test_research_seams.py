"""research 類 issue 的 Test seams 免填（#228 追加）：feature、bug 維持必填；research 依 kind 或標籤免填。
body_lint（含命令列的 --labels）、03-research 表單、lead_run.verify 對 research 標籤的閘門一致。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
GATES = os.path.join(HERE, "..", "gates")
sys.path.insert(0, HERE)
sys.path.insert(0, GATES)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import body_lint  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_body_lint import issue  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

FORMS = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "templates", "github", "ISSUE_TEMPLATE")


class ResearchLintTest(unittest.TestCase):
    def test_research_without_seams_section_passes(self):
        self.assertEqual(body_lint.check_issue(issue(drop="Test seams"), "research"), [])

    def test_research_with_form_placeholder_or_no_seams_text_passes(self):
        for text in ("_No response_", "無（研究類，沒有行為變更）", "無"):
            self.assertEqual(body_lint.check_issue(issue("###", seams_text=text), "research"), [], text)

    def test_research_with_seams_in_any_shape_is_not_validated(self):
        self.assertEqual(body_lint.check_issue(issue(seams_text="- 隨便寫"), "research"), [])

    def test_feature_and_bug_still_require_seams(self):
        for kind in ("feature", "bug"):
            for text in ("_No response_", "無（研究類）"):
                errs = body_lint.check_issue(issue("###", seams_text=text), kind)
                self.assertTrue(any("Test seams" in e for e in errs), (kind, text, errs))
            errs = body_lint.check_issue(issue(drop="Test seams"), kind)
            self.assertTrue(any("Test seams" in e for e in errs), (kind, errs))

    def test_research_still_requires_the_other_sections(self):
        for title in ("任務目標", "內容", "驗收標準", "相關"):
            errs = body_lint.check_issue(issue(drop=title), "research")
            self.assertTrue(any(title in e for e in errs), (title, errs))

    def test_kind_from_labels(self):
        self.assertEqual(body_lint.kind_from_labels(["research"], "feature"), "research")
        self.assertEqual(body_lint.kind_from_labels(["bug", "x"], "feature"), "feature")
        self.assertEqual(body_lint.kind_from_labels([], "bug"), "bug")


class ResearchCliTest(unittest.TestCase):
    def run_cli(self, text, *extra):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue", f.name, *extra],
                              capture_output=True, text=True)

    def test_labels_research_makes_seams_optional(self):
        text = issue(drop="Test seams")
        self.assertEqual(self.run_cli(text, "--labels", "research").returncode, 0)
        self.assertEqual(self.run_cli(text, "--labels", "bug,backlog").returncode, 1)
        self.assertEqual(self.run_cli(text).returncode, 1)


@unittest.skipIf(yaml is None, "需要 PyYAML 才驗證表單結構")
class ResearchFormTest(unittest.TestCase):
    def required(self, name):
        with open(os.path.join(FORMS, name), encoding="utf-8") as f:
            d = yaml.safe_load(f)
        return {b["id"]: b["validations"]["required"] for b in d["body"] if b.get("type") == "textarea"}

    def test_research_form_seams_optional_others_required(self):
        req = self.required("03-research.yml")
        self.assertIs(req["seams"], False)
        self.assertTrue(all(v for k, v in req.items() if k != "seams"), req)

    def test_feature_and_bug_forms_keep_seams_required(self):
        for name in ("01-feature.yml", "02-bug.yml"):
            self.assertIs(self.required(name)["seams"], True, name)


class ResearchLeadGateTest(unittest.TestCase):
    """lead_run.verify 對有 research 標籤的 issue 不要求 Test seams（與 body_lint 的 research 豁免一致）。"""
    NO_SEAMS = "\n\n".join(f"## {t}\n{b}" for t, b in (("任務目標", "查資料"), ("內容", "調查"), ("驗收標準", "- [ ] 有結論"), ("相關", "- 上層：#1"))) + "\n"

    class LabelIO(tlr.FakeIO):
        def __init__(self, labels, **kw):
            super().__init__(**kw)
            self.labels = set(labels)

        def has_label(self, issue, label):
            return label in self.labels

    def drive(self):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        return d

    def run_verify(self, labels):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        r, d, _ = tlr.make(tmp, drive=self.drive(), io=self.LabelIO(labels, body=self.NO_SEAMS))
        return r.verify(7), d

    def test_research_label_skips_seams_and_seam_format_gates(self):
        res, d = self.run_verify(["research"])
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_without_research_label_missing_seams_still_blocks(self):
        res, d = self.run_verify(["enhancement"])
        self.assertEqual(res.get("decision", {}).get("kind"), "seam_change")
        self.assertEqual(d.calls, [])


if __name__ == "__main__":
    unittest.main()
