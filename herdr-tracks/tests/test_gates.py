import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

R = "a1b2c3d4" * 5
G = "e5f6a7b8" * 5
F = "0f9e8d7c" * 5
R2 = "c3d4e5f6" * 5
RED_MSG = ("指令：\n  python3 -I -m unittest discover -s tests\n\n失敗輸出摘要：\n  FAIL: test_new\n\n為何因預期原因失敗：\n  尚未實作\n\n對應 seam：x\n")
GREEN_MSG = "指令：\n  t\n\n通過輸出：\n  OK\n\nRed: " + R + "\n"
REFACTOR_MSG = ("指令：\n  t\n\n整理前後測試：\n  綠到綠\n\n未改行為與測試檔：\n  確認\n\nGreen: " + G + "\n")
SECTIONS = ("## 事件\n只處理一件事\n\n## Commit 對照表\n| 行為 | 紅 | 綠 |\n|---|---|---|\n| 新行為 | " + R + " | " + G + " |\n\n"
            "## Test seams\n- x｜抓得到：a｜抓不到：b\n\n## 未涵蓋\n無\n\n## 檢查結果\n隱私掃描與全部測試通過\n")
BODY = "Closes #7\n\n" + SECTIONS


def commit(subject, files=None, sha=None, body=""):
    return {"sha": sha or "b" * 40, "subject": subject, "body": body,
            "files": files if files is not None else [{"path": "src/a.py", "additions": 5, "deletions": 1}]}


def red(sha=R, subject="test(x): red — 新行為（#7）"):
    return commit(subject, [{"path": "tests/test_a.py", "additions": 10, "deletions": 0}], sha, RED_MSG)


def green(sha=G, body=GREEN_MSG, subject="feat(x): 實作新行為（#7）"):
    return commit(subject, None, sha, body)


def pr(body=BODY, commits=None, files=None, comments=None):
    commits = commits if commits is not None else [red(), green()]
    files = files if files is not None else [
        {"path": "src/a.py", "additions": 5, "deletions": 1},
        {"path": "tests/test_a.py", "additions": 10, "deletions": 0},
    ]
    return {"title": "feat(x): 新行為", "body": body, "commits": commits, "files": files,
            "comments": comments or []}


def result(res, name):
    return next((r for r in res if r["name"] == name), {"name": name, "status": "missing", "detail": "沒有這個閘門"})


class GateTest(unittest.TestCase):
    def test_all_pass(self):
        res = pr_gates.evaluate(pr())
        self.assertEqual([r["name"] for r in res if r["level"] == "gate" and r["status"] == "fail"], [])

    def test_closes_exactly_one(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "closes_exactly_one")["status"], "pass")
        two = pr(body="Closes #7\nCloses #8\n" + SECTIONS)
        self.assertEqual(result(pr_gates.evaluate(two), "closes_exactly_one")["status"], "fail")
        none = pr(body=SECTIONS)
        self.assertEqual(result(pr_gates.evaluate(none), "closes_exactly_one")["status"], "fail")

    def test_same_issue_repeated_counts_once(self):
        r = pr(body="Closes #7\nfixes #7\n" + SECTIONS)
        self.assertEqual(result(pr_gates.evaluate(r), "closes_exactly_one")["status"], "pass")

    def test_old_description_evidence_gates_are_gone(self):
        names = [r["name"] for r in pr_gates.evaluate(pr())]
        self.assertNotIn("red_green_evidence", names)
        self.assertNotIn("red_green_commit_pair", names)

    def test_chain_passes_for_red_then_green(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "commit_chain")["status"], "pass")

    def test_green_without_red_reference_fails(self):
        r = pr(commits=[red(), green(body=GREEN_MSG.replace("Red: " + R, ""))])
        self.assertEqual(result(pr_gates.evaluate(r), "commit_chain")["status"], "fail")

    def test_green_referencing_unknown_sha_fails(self):
        r = pr(commits=[red(), green(body=GREEN_MSG.replace(R, "9" * 40))])
        res = result(pr_gates.evaluate(r), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("不存在", res["detail"])

    def test_green_must_come_after_red(self):
        r = pr(commits=[green(), red()])
        res = result(pr_gates.evaluate(r), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("順序", res["detail"])

    def test_red_without_green_fails(self):
        r = pr(commits=[red()])
        res = result(pr_gates.evaluate(r), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("沒有對應的綠", res["detail"])

    def test_green_referencing_a_non_red_commit_fails(self):
        other = commit("docs(x): 說明（#7）", [{"path": "a.md", "additions": 1, "deletions": 0}], R)
        r = pr(commits=[other, green()])
        self.assertEqual(result(pr_gates.evaluate(r), "commit_chain")["status"], "fail")

    def multi(self, refs, commits_before=(), commits_after=()):
        body = GREEN_MSG.replace("Red: " + R + "\n", "".join("Red: " + s + "\n" for s in refs))
        return pr(body=BODY.replace(" |\n\n## Test seams", " " + R2 + " |\n\n## Test seams"),
                  commits=[red(), *commits_before, green(body=body), *commits_after])

    def test_one_green_may_reference_several_earlier_reds(self):
        r = self.multi([R, R2], commits_before=[red(R2, "test(x): red — 第二個行為（#7）")])
        res = pr_gates.evaluate(r)
        self.assertEqual(result(res, "commit_chain")["status"], "pass", result(res, "commit_chain")["detail"])
        self.assertEqual([x["name"] for x in res if x["level"] == "gate" and x["status"] == "fail"], [])

    def test_extra_red_reference_to_an_unknown_sha_fails(self):
        res = result(pr_gates.evaluate(self.multi([R, "9" * 40])), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("9" * 7, res["detail"])
        self.assertIn("不存在", res["detail"])

    def test_extra_red_reference_to_a_non_red_commit_fails(self):
        other = commit("docs(x): 說明（#7）", [{"path": "a.md", "additions": 1, "deletions": 0}], R2)
        res = result(pr_gates.evaluate(self.multi([R, R2], commits_before=[other])), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("不是紅 commit", res["detail"])

    def test_extra_red_reference_to_a_later_red_fails(self):
        g2 = "5e6f7a8b" * 5
        later = [red(R2, "test(x): red — 第二個行為（#7）"), green(g2, GREEN_MSG.replace(R, R2), "fix(x): 第二個行為（#7）")]
        res = result(pr_gates.evaluate(self.multi([R, R2], commits_after=later)), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("順序", res["detail"])

    def test_red_left_out_of_every_green_still_fails(self):
        res = result(pr_gates.evaluate(self.multi([R], commits_before=[red(R2, "test(x): red — 第二個行為（#7）")])),
                     "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn(R2[:7], res["detail"])
        self.assertIn("沒有對應的綠", res["detail"])

    def test_abbreviated_sha_reference_is_accepted(self):
        r = pr(commits=[red(), green(body=GREEN_MSG.replace(R, R[:9]))])
        self.assertEqual(result(pr_gates.evaluate(r), "commit_chain")["status"], "pass")

    def test_fix_round_adds_a_second_pair(self):
        r2, g2 = "1a2b3c4d" * 5, "5e6f7a8b" * 5
        more = [red(r2, "test(x): red — 退回修正的行為（#7）"), green(g2, GREEN_MSG.replace(R, r2), "fix(x): 退回修正（#7）")]
        body = BODY.replace("\n\n## Test seams", "\n| 修正 | " + r2 + " | " + g2 + " |\n\n## Test seams")
        res = pr_gates.evaluate(pr(body=body, commits=[red(), green()] + more))
        self.assertEqual(result(res, "commit_chain")["status"], "pass")
        self.assertEqual(result(res, "commit_table")["status"], "pass")

    def test_docs_only_pr_skips_chain(self):
        r = pr(body="Closes #7\n\n" + SECTIONS.replace(R, "").replace(G, ""),
               commits=[commit("docs(x): 說明（#7）", [{"path": ".agents/skills/tdd-workflow/references/a.md", "additions": 3, "deletions": 0}])],
               files=[{"path": ".agents/skills/tdd-workflow/references/a.md", "additions": 3, "deletions": 0}])
        self.assertEqual(result(pr_gates.evaluate(r), "commit_chain")["status"], "skip")

    def test_description_shas_must_exist_in_history(self):
        r = pr(body=BODY + "\n參考 deadbee1234 與 " + "7" * 40 + "\n")
        res = result(pr_gates.evaluate(r), "description_shas")
        self.assertEqual(res["status"], "fail")
        self.assertIn("deadbee1234", res["detail"])
        self.assertEqual(result(pr_gates.evaluate(pr()), "description_shas")["status"], "pass")

    def test_description_shas_ignore_decision_ids(self):
        for prefix in ("coordinator", "owner"):
            with self.subTest(prefix=prefix):
                res = pr_gates.gate_description_shas(pr(body=f"依 {prefix}-4b725d0134 的實測"))
                self.assertEqual(res["status"], "pass", res["detail"])

    def test_description_shas_check_other_tokens_on_decision_line(self):
        for token in ("deadbee123", "unknown-deadbee123"):
            with self.subTest(token=token):
                body = f"依 coordinator-4881c62467，參考 {token}"
                res = pr_gates.gate_description_shas(pr(body=body))
                self.assertEqual(res["status"], "fail")
                self.assertIn("deadbee123", res["detail"])
                self.assertNotIn("4881c62467", res["detail"])

    def test_description_shas_check_words_ending_with_decision_prefix(self):
        for token in ("subcoordinator-deadbee123", "xowner-deadbee123"):
            with self.subTest(token=token):
                body = f"依 coordinator-4881c62467，參考 {token}"
                res = pr_gates.gate_description_shas(pr(body=body))
                self.assertEqual(res["status"], "fail")
                self.assertIn("deadbee123", res["detail"])
                self.assertNotIn("4881c62467", res["detail"])

    def test_description_shas_ignore_decision_ids_in_markers_and_punctuation(self):
        for body in ("[decision:owner-4b725d0134]", "`coordinator-4b725d0134`", "依據\ncoordinator-4b725d0134，移至 #814"):
            with self.subTest(body=body):
                res = pr_gates.gate_description_shas(pr(body=body))
                self.assertEqual(res["status"], "pass", res["detail"])

    def test_description_shas_check_decision_prefix_with_other_lengths(self):
        for tail in ("deadbe1", "deadbee12345", "deadbee1" * 5):
            with self.subTest(tail=tail):
                body = f"依 coordinator-4881c62467，參考 owner-{tail}"
                res = pr_gates.gate_description_shas(pr(body=body))
                self.assertEqual(res["status"], "fail")
                self.assertIn(tail, res["detail"])
                self.assertNotIn("4881c62467", res["detail"])

    def test_description_shas_check_bare_token_equal_to_decision_tail(self):
        body = "依 owner-4881c62467 與 coordinator-4b725d0134，參考 4b725d0134"
        res = pr_gates.gate_description_shas(pr(body=body))
        self.assertEqual(res["status"], "fail")
        self.assertIn("4b725d0134", res["detail"])
        self.assertNotIn("4881c62467", res["detail"])

    def test_commit_links_in_description_are_checked(self):
        r = pr(body=BODY + "\nhttps://github.com/o/r/commit/" + "6" * 40 + "\n")
        self.assertEqual(result(pr_gates.evaluate(r), "description_shas")["status"], "fail")
        ok = pr(body=BODY + "\nhttps://github.com/o/r/commit/" + R + "\n")
        self.assertEqual(result(pr_gates.evaluate(ok), "description_shas")["status"], "pass")

    def test_table_must_list_every_red_green_and_refactor_commit(self):
        missing = pr(body=BODY.replace(G, "完成"))
        self.assertEqual(result(pr_gates.evaluate(missing), "commit_table")["status"], "fail")
        self.assertEqual(result(pr_gates.evaluate(pr()), "commit_table")["status"], "pass")

    def test_refactor_must_reference_an_existing_green(self):
        rf = commit("refactor(x): （REFACTOR）整理（#7）", None, F, REFACTOR_MSG)
        ok = pr(body=BODY.replace("\n\n## Test seams", "\n| 整理 | " + F + " | |\n\n## Test seams"), commits=[red(), green(), rf])
        self.assertEqual(result(pr_gates.evaluate(ok), "commit_chain")["status"], "pass")
        bad = commit("refactor(x): （REFACTOR）整理（#7）", None, F, REFACTOR_MSG.replace(G, "8" * 40))
        r = pr(body=ok["body"], commits=[red(), green(), bad])
        res = result(pr_gates.evaluate(r), "commit_chain")
        self.assertEqual(res["status"], "fail")
        self.assertIn("Green", res["detail"])

    def test_commit_messages_must_pass_commit_lint(self):
        r = pr(commits=[red(), green(body="指令：\n  t\n\nRed: " + R + "\n")])
        res = result(pr_gates.evaluate(r), "commit_messages")
        self.assertEqual(res["status"], "fail")
        self.assertIn("通過輸出", res["detail"])
        self.assertEqual(result(pr_gates.evaluate(pr()), "commit_messages")["status"], "pass")

    def test_description_needs_the_five_sections(self):
        for title in ("事件", "Commit 對照表", "Test seams", "未涵蓋", "檢查結果"):
            r = pr(body=BODY.replace("## " + title, "## 其他"))
            res = result(pr_gates.evaluate(r), "pr_description_format")
            self.assertEqual(res["status"], "fail", title)
            self.assertIn(title, res["detail"])
        self.assertEqual(result(pr_gates.evaluate(pr()), "pr_description_format")["status"], "pass")

    def test_pasted_evidence_in_description_warns(self):
        r = pr(body=BODY + "\n## Red evidence\n輸出\n")
        self.assertEqual(result(pr_gates.evaluate(r), "evidence_not_in_description")["status"], "warn")
        self.assertEqual(result(pr_gates.evaluate(pr()), "evidence_not_in_description")["status"], "pass")

    def test_refactor_must_not_touch_tests(self):
        bad = pr(commits=pr()["commits"] + [commit("refactor(x): （REFACTOR）整理（#7）",
                                                   [{"path": "tests/test_a.py", "additions": 1, "deletions": 1}])])
        self.assertEqual(result(pr_gates.evaluate(bad), "refactor_no_test_change")["status"], "fail")
        ok = pr(commits=pr()["commits"] + [commit("refactor(x): （REFACTOR）整理（#7）")])
        self.assertEqual(result(pr_gates.evaluate(ok), "refactor_no_test_change")["status"], "pass")

    def test_no_refactor_commit_is_skip(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "refactor_no_test_change")["status"], "skip")

    def test_privacy_in_body_and_comments(self):
        leak = "ssh u@" + "172." + "16.0.9"
        r = pr(body=BODY + leak)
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

    def test_handoff_type_errors_fail_in_pr_gate(self):
        good = {"phase": "build", "role": "builder", "issue": 7, "pr": 8, "head_sha": "abc1234",
                "status": "ok", "decisions": [], "blockers": [], "next": "review", "task_hash": "h"}
        cfg = {"require_handoff": True}
        for bad, needle in ((dict(good, issue="7"), "issue 必須是整數"),
                            (dict(good, pr="8"), "pr 必須是整數或 null"),
                            (dict(good, phase="ship"), "phase 不合法"),
                            (dict(good, decisions="none"), "decisions 必須是陣列"),
                            (dict(good, extra=1), "未知欄位 extra")):
            with self.subTest(needle=needle):
                r = pr(comments=[{"body": "說明\n```json\n" + json.dumps(bad) + "\n```\n"}])
                res = result(pr_gates.evaluate(r, cfg), "handoff_schema")
                self.assertEqual(res["status"], "fail")
                self.assertIn(needle, res["detail"])

    def test_handoff_optional_by_default(self):
        self.assertEqual(result(pr_gates.evaluate(pr()), "handoff_schema")["status"], "skip")

    def test_handoff_required_but_absent_fails(self):
        r = pr()
        self.assertEqual(result(pr_gates.evaluate(r, {"require_handoff": True}), "handoff_schema")["status"], "fail")


class WarnTest(unittest.TestCase):
    def test_commit_size_warning_and_override(self):
        big = commit("feat(x): 大（#7）", [{"path": "src/a.py", "additions": 400, "deletions": 0}], G, GREEN_MSG)
        r = pr(commits=[red(), big])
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
