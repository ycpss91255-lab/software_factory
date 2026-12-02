"""PR 品質閘門與警示（#126）。全部用假的 PR 快照，不連 GitHub。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

EVID = "## Red evidence\n指令與失敗輸出\n\n## Green evidence\n同一指令通過\n"


def commit(subject, files=None):
    return {"sha": "a" * 7, "subject": subject,
            "files": files if files is not None else [{"path": "src/a.py", "additions": 5, "deletions": 1}]}


def pr(body="Closes #7\n" + EVID, commits=None, files=None, comments=None):
    commits = commits if commits is not None else [
        commit("test(x): red — 新行為（#7）", [{"path": "tests/test_a.py", "additions": 10, "deletions": 0}]),
        commit("feat(x): 實作新行為（#7）"),
    ]
    files = files if files is not None else [
        {"path": "src/a.py", "additions": 5, "deletions": 1},
        {"path": "tests/test_a.py", "additions": 10, "deletions": 0},
    ]
    return {"title": "feat(x): 新行為", "body": body, "commits": commits, "files": files,
            "comments": comments or []}


def result(res, name):
    return next(r for r in res if r["name"] == name)


class GateTest(unittest.TestCase):
    def test_all_pass(self):
        res = pr_gates.evaluate(pr())
        self.assertEqual([r["name"] for r in res if r["level"] == "gate" and r["status"] == "fail"], [])

    def test_closes_exactly_one(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "closes_exactly_one")["status"], "pass")
        two = pr(body="Closes #7\nCloses #8\n" + EVID)
        self.assertEqual(result(pr_gates.evaluate(two), "closes_exactly_one")["status"], "fail")
        none = pr(body=EVID)
        self.assertEqual(result(pr_gates.evaluate(none), "closes_exactly_one")["status"], "fail")

    def test_same_issue_repeated_counts_once(self):
        r = pr(body="Closes #7\nfixes #7\n" + EVID)
        self.assertEqual(result(pr_gates.evaluate(r), "closes_exactly_one")["status"], "pass")

    def test_behavior_change_needs_evidence_sections(self):
        r = pr(body="Closes #7\n沒有證據\n")
        self.assertEqual(result(pr_gates.evaluate(r), "red_green_evidence")["status"], "fail")

    def test_empty_evidence_section_fails(self):
        r = pr(body="Closes #7\n## Red evidence\n\n## Green evidence\n\n")
        self.assertEqual(result(pr_gates.evaluate(r), "red_green_evidence")["status"], "fail")

    def test_docs_only_pr_skips_evidence(self):
        r = pr(body="Closes #7\n純文件\n",
               commits=[commit("docs(x): 說明（#7）", [{"path": "docs/a.md", "additions": 3, "deletions": 0}])],
               files=[{"path": "docs/a.md", "additions": 3, "deletions": 0}])
        self.assertEqual(result(pr_gates.evaluate(r), "red_green_evidence")["status"], "skip")

    def test_needs_red_green_commit_pair(self):
        r = pr(commits=[commit("feat(x): 實作新行為（#7）")])
        self.assertEqual(result(pr_gates.evaluate(r), "red_green_commit_pair")["status"], "fail")

    def test_green_must_come_after_red(self):
        r = pr(commits=[commit("feat(x): 實作新行為（#7）"),
                        commit("test(x): red — 新行為（#7）")])
        self.assertEqual(result(pr_gates.evaluate(r), "red_green_commit_pair")["status"], "fail")

    def test_refactor_must_not_touch_tests(self):
        bad = pr(commits=pr()["commits"] + [commit("refactor(x): 整理（REFACTOR）（#7）",
                                                   [{"path": "tests/test_a.py", "additions": 1, "deletions": 1}])])
        self.assertEqual(result(pr_gates.evaluate(bad), "refactor_no_test_change")["status"], "fail")
        ok = pr(commits=pr()["commits"] + [commit("refactor(x): 整理（REFACTOR）（#7）")])
        self.assertEqual(result(pr_gates.evaluate(ok), "refactor_no_test_change")["status"], "pass")

    def test_no_refactor_commit_is_skip(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "refactor_no_test_change")["status"], "skip")

    def test_privacy_in_body_and_comments(self):
        leak = "ssh u@" + "172." + "16.0.9"
        r = pr(body="Closes #7\n" + EVID + leak)
        self.assertEqual(result(pr_gates.evaluate(r), "privacy_clean")["status"], "fail")
        r2 = pr(comments=[{"body": "路徑 /ho" + "me/someone/x"}])
        self.assertEqual(result(pr_gates.evaluate(r2), "privacy_clean")["status"], "fail")
        self.assertEqual(result(pr_gates.evaluate(pr()), "privacy_clean")["status"], "pass")

    def test_handoff_schema(self):
        good = {"phase": "build", "role": "builder", "issue": 7, "pr": 8, "head_sha": "abc1234",
                "status": "ok", "decisions": [], "blockers": [], "next": "review", "task_hash": "h"}
        body = "完成\n```json\n" + json.dumps(good) + "\n```\n"
        cfg = {"require_handoff": True}
        ok = pr(comments=[{"body": body}])
        self.assertEqual(result(pr_gates.evaluate(ok, cfg), "handoff_schema")["status"], "pass")
        bad = dict(good, status="maybe")
        r = pr(comments=[{"body": "```json\n" + json.dumps(bad) + "\n```"}])
        self.assertEqual(result(pr_gates.evaluate(r, cfg), "handoff_schema")["status"], "fail")
        missing = {k: v for k, v in good.items() if k != "head_sha"}
        r2 = pr(comments=[{"body": "```json\n" + json.dumps(missing) + "\n```"}])
        self.assertEqual(result(pr_gates.evaluate(r2, cfg), "handoff_schema")["status"], "fail")

    def test_handoff_optional_by_default(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "handoff_schema")["status"], "skip")

    def test_handoff_required_but_absent_fails(self):
        r = pr()
        self.assertEqual(result(pr_gates.evaluate(r, {"require_handoff": True}), "handoff_schema")["status"], "fail")


class WarnTest(unittest.TestCase):
    def test_commit_size_warning_and_override(self):
        big = commit("feat(x): 大", [{"path": "src/a.py", "additions": 400, "deletions": 0}])
        r = pr(commits=[commit("test(x): red — a（#7）", [{"path": "tests/test_a.py", "additions": 1, "deletions": 0}]), big])
        res = pr_gates.evaluate(r)
        self.assertEqual(result(res, "commit_lines")["status"], "warn")
        res2 = pr_gates.evaluate(r, {"max_commit_lines": 1000})
        self.assertEqual(result(res2, "commit_lines")["status"], "pass")

    def test_pr_files_warning(self):
        files = [{"path": f"src/f{i}.py", "additions": 1, "deletions": 0} for i in range(60)]
        res = pr_gates.evaluate(pr(files=files))
        self.assertEqual(result(res, "pr_files")["status"], "warn")

    def test_pr_commits_warning(self):
        cs = pr()["commits"] + [commit(f"docs(x): {i}（#7）") for i in range(30)]
        res = pr_gates.evaluate(pr(commits=cs))
        self.assertEqual(result(res, "pr_commits")["status"], "warn")

    def test_warnings_never_fail_exit_code(self):
        files = [{"path": f"src/f{i}.py", "additions": 1, "deletions": 0} for i in range(60)]
        res = pr_gates.evaluate(pr(files=files))
        self.assertEqual(pr_gates.exit_code(res), 0)

    def test_gate_failure_sets_exit_code(self):
        res = pr_gates.evaluate(pr(body="沒有 closes"))
        self.assertEqual(pr_gates.exit_code(res), 1)

    def test_thresholds_marked_uncalibrated(self):
        self.assertTrue(pr_gates.DEFAULTS_NOTE)
        self.assertIn("待校準", pr_gates.DEFAULTS_NOTE)


class ChecklistTest(unittest.TestCase):
    def test_judgment_items_need_reason(self):
        items = pr_gates.judgment_checklist()
        self.assertGreaterEqual(len(items), 5)
        for it in items:
            self.assertTrue(it["question"].endswith("？"))
            self.assertTrue(it["require_reason"])


class CliTest(unittest.TestCase):
    def test_cli_reads_snapshot_and_returns_code(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "pr.json")
            json.dump(pr(), open(p, "w", encoding="utf-8"))
            self.assertEqual(pr_gates.main([p]), 0)
            json.dump(pr(body="x"), open(p, "w", encoding="utf-8"))
            self.assertEqual(pr_gates.main([p]), 1)

    def test_config_toml_override(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "pr.json")
            c = os.path.join(d, "gates.toml")
            files = [{"path": f"src/f{i}.py", "additions": 1, "deletions": 0} for i in range(60)]
            json.dump(pr(files=files), open(p, "w", encoding="utf-8"))
            open(c, "w", encoding="utf-8").write("max_pr_files = 100\n")
            res = pr_gates.evaluate(json.load(open(p, encoding="utf-8")), pr_gates.load_config(c))
            self.assertEqual(result(res, "pr_files")["status"], "pass")


if __name__ == "__main__":
    unittest.main()
