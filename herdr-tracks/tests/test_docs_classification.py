"""紅綠閘門的文件判定改為白名單路徑（#315）：執行期資產放進 docs/、改副檔名為 .txt 仍要求紅綠鏈。全部用假 PR 快照。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

BODY = ("Closes #7\n\n## 事件\n只處理一件事\n\n## Commit 對照表\n無行為變更\n\n## Test seams\n- x｜抓得到：a｜抓不到：b\n\n"
        "## 未涵蓋\n無\n\n## 檢查結果\n全部測試通過\n")


def docs_pr(*paths):
    files = [{"path": p, "additions": 3, "deletions": 0} for p in paths]
    return {"title": "docs(x): 說明", "body": BODY, "comments": [], "files": files,
            "commits": [{"sha": "c" * 40, "subject": "docs(x): 說明（#7）", "body": "", "files": files}]}


def chain(*paths):
    return next(r for r in pr_gates.evaluate(docs_pr(*paths)) if r["name"] == "commit_chain")["status"]


class DocsWhitelistTest(unittest.TestCase):
    def test_pure_docs_still_skip(self):
        for p in ("herdr-tracks/skills/tdd-workflow/references/gates.md", "herdr-tracks/README.md", "README.md",
                  "worktree-tools/README.md", "herdr-tracks/skills/tdd-workflow/SKILL.md", "LICENSE", ".gitignore"):
            with self.subTest(path=p):
                self.assertEqual(chain(p), "skip")

    def test_runtime_assets_need_chain(self):
        for p in ("herdr-tracks/init/i18n/en.toml", "herdr-tracks/policy.default.toml",
                  "herdr-tracks/skills/tdd-workflow/templates/pr.md",
                  "herdr-tracks/skills/tdd-workflow/templates/commit-red.txt",
                  "herdr-tracks/skills/tdd-workflow-init/templates/github/pull_request_template.md"):
            with self.subTest(path=p):
                self.assertEqual(chain(p), "fail")

    def test_bypass_program_asset_under_docs_dir(self):
        for p in ("docs/run.py", "docs/strings.toml", "herdr-tracks/docs/policy.toml", "docs/notes.md"):
            with self.subTest(path=p):
                self.assertEqual(chain(p), "fail")

    def test_bypass_renamed_to_txt(self):
        for p in ("herdr-tracks/init/i18n/en.txt", "notes.txt", "herdr-tracks/skills/tdd-workflow/references/x.txt"):
            with self.subTest(path=p):
                self.assertEqual(chain(p), "fail")

    def test_bypass_program_under_references(self):
        self.assertEqual(chain("herdr-tracks/skills/tdd-workflow/references/run.py"), "fail")
        self.assertEqual(chain("herdr-tracks/skills/tdd-workflow/references/sub/a.md"), "fail")

    def test_mixed_pr_needs_chain(self):
        self.assertEqual(chain("herdr-tracks/README.md", "herdr-tracks/init/i18n/zh_TW.toml"), "fail")

    def test_lookalike_names_are_not_docs(self):
        for p in ("NOT_README.md", "README.md.py", "xSKILL.md", "LICENSE.py"):
            with self.subTest(path=p):
                self.assertEqual(chain(p), "fail")


if __name__ == "__main__":
    unittest.main()
