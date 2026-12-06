"""預檢：目標 repo 是否已有 issue／PR 模板（#228）。只提示、不阻擋，全程唯讀。"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402

TPL = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "templates", "github")
NAME = "目標 repo 的 issue／PR 模板"


def rows_of(src):
    rows = []
    preflight.check_templates(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), src)
    return rows


class CheckTemplatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.src = os.path.join(self.tmp, "demo_ws", "src")
        os.makedirs(self.src)

    def install(self, skip=()):
        for root, _, names in os.walk(TPL):
            for n in names:
                rel = os.path.relpath(os.path.join(root, n), TPL)
                if rel in skip:
                    continue
                dest = os.path.join(self.src, ".github", rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy(os.path.join(root, n), dest)

    def test_missing_templates_is_a_non_blocking_hint_naming_the_tool(self):
        rows = rows_of(self.src)
        self.assertEqual(len(rows), 1)
        ok, name, detail, _ = rows[0]
        self.assertEqual(name, NAME)
        self.assertTrue(ok, "只提示，不阻擋")
        for needle in ("缺少", "issue forms", "config.yml", "pull_request_template.md", "init_templates.py", "--apply"):
            self.assertIn(needle, detail, needle)

    def test_complete_templates_report_present(self):
        self.install()
        ok, _, detail, _ = rows_of(self.src)[0]
        self.assertTrue(ok)
        self.assertIn("齊全", detail)
        self.assertNotIn("缺少", detail)

    def test_partial_lists_only_what_is_missing(self):
        self.install(skip=("pull_request_template.md",))
        _, _, detail, _ = rows_of(self.src)[0]
        self.assertIn("pull_request_template.md", detail)
        self.assertNotIn("config.yml", detail)

    def test_blank_issues_enabled_warns(self):
        self.install()
        cfg = os.path.join(self.src, ".github", "ISSUE_TEMPLATE", "config.yml")
        open(cfg, "w").write("blank_issues_enabled: true\n")
        _, _, detail, _ = rows_of(self.src)[0]
        self.assertIn("blank_issues_enabled", detail)

    def test_check_never_writes(self):
        rows_of(self.src)
        self.assertFalse(os.path.exists(os.path.join(self.src, ".github")))


class CollectTest(unittest.TestCase):
    def collect(self, cfg, d):
        return preflight.collect(cfg, run=lambda c, timeout=15, env=None: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=d)

    def test_not_checked_without_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse([r for r in self.collect({}, d) if r[1] == NAME])

    def test_checked_when_workspace_given(self):
        with tempfile.TemporaryDirectory() as d:
            ws = os.path.join(d, "demo_ws")
            os.makedirs(os.path.join(ws, "src"))
            rows = [r for r in self.collect({"workspace": {"ws_dir": ws}}, d) if r[1] == NAME]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][0])


if __name__ == "__main__":
    unittest.main()
