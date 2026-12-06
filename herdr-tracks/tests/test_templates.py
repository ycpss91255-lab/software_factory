"""issue 與 PR 模板來源（#228）：YAML issue forms 三種、config.yml、pull_request_template.md，欄位對應 issue.md。
模板由 init 建立到目標 repo；這裡只驗證來源檔的結構，不連 GitHub。"""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
TPL = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow", "templates")
GH = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "templates", "github")
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import body_lint  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

FORMS = {"01-feature.yml": ("enhancement", "feature"), "02-bug.yml": ("bug", "bug"), "03-research.yml": ("research", "research")}
FIELDS = {"goal": "任務目標", "content": "內容", "seams": "Test seams", "acceptance": "驗收標準", "related": "相關"}


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@unittest.skipIf(yaml is None, "需要 PyYAML 才驗證表單結構")
class FormsTest(unittest.TestCase):
    def load(self, name):
        return yaml.safe_load(read(os.path.join(GH, "ISSUE_TEMPLATE", name)))

    def test_three_forms_with_numeric_prefix_exist(self):
        files = sorted(os.listdir(os.path.join(GH, "ISSUE_TEMPLATE")))
        self.assertEqual([f for f in files if f.endswith(".yml") and f != "config.yml"], sorted(FORMS))

    def test_each_form_has_the_five_issue_md_fields_as_textareas_required_except_research_seams(self):
        for name, (label, _) in FORMS.items():
            d = self.load(name)
            self.assertIn(label, d["labels"], name)
            self.assertTrue(d["name"] and d["description"] and d["title"], name)
            by_id = {b["id"]: b for b in d["body"] if b.get("type") == "textarea"}
            self.assertEqual(sorted(by_id), sorted(FIELDS), name)
            for fid, title in FIELDS.items():
                self.assertEqual(by_id[fid]["attributes"]["label"], title, (name, fid))
                exempt = name == "03-research.yml" and fid == "seams"   # research 類的 Test seams 免填（#228 追加）
                self.assertIs(by_id[fid]["validations"]["required"], not exempt, (name, fid))

    def test_seams_field_explains_the_line_format(self):
        for name in FORMS:
            d = self.load(name)
            seams = next(b for b in d["body"] if b.get("id") == "seams")
            text = seams["attributes"].get("description", "") + seams["attributes"].get("placeholder", "")
            self.assertIn("介面｜抓得到：", text, name)
            self.assertIn("抓不到：", text, name)

    def test_rendered_form_passes_body_lint(self):
        """網頁 forms 把每個欄位渲染成「### 標籤」加內容；渲染結果要通過 issue_lint。"""
        sample = {"goal": "讓 demo 支援空輸入。", "content": "新增解析函式。",
                  "seams": "- demo.run(x)｜抓得到：輸入輸出對應｜抓不到：效能", "acceptance": "- [ ] 空輸入回傳空清單",
                  "related": "- 上層：#141"}
        for name, (_, kind) in FORMS.items():
            d = self.load(name)
            text = "\n\n".join(f"### {b['attributes']['label']}\n\n{sample[b['id']]}" for b in d["body"] if b.get("type") == "textarea")
            self.assertEqual(body_lint.check_issue(text, kind), [], name)

    def test_config_disables_blank_issues(self):
        d = yaml.safe_load(read(os.path.join(GH, "ISSUE_TEMPLATE", "config.yml")))
        self.assertIs(d["blank_issues_enabled"], False)


class PrTemplateTest(unittest.TestCase):
    def test_pull_request_template_matches_pr_md_and_passes_format(self):
        tpl = read(os.path.join(GH, "pull_request_template.md"))
        self.assertEqual(tpl, read(os.path.join(TPL, "pr.md")))
        self.assertEqual([e for e in body_lint.check_pr(tpl) if "SHA" in e], ["Commit 對照表需要列出 commit SHA（紅／綠／整理）"])

    def test_issue_md_mentions_forms_and_heading_levels(self):
        text = read(os.path.join(TPL, "issue.md"))
        self.assertIn("ISSUE_TEMPLATE", text)
        self.assertIn("###", text)
        self.assertIn("body_lint.py", text)


if __name__ == "__main__":
    unittest.main()
