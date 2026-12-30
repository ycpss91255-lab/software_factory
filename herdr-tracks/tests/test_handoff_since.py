import json
import os
from pathlib import Path
import tempfile
import unittest

from _snapshot_gh import snapshot_reply
from test_review_handoff_gate import GOOD, HEAD, ReviewsGh
import lead_run
import pr_gates


OLD = "2020-01-01T00:00:00Z"
SINCE = "2020-01-02T00:00:00Z"
NEW = "2020-01-03T00:00:00Z"
SETTING = {"version": 2, "shas": [HEAD], "since": SINCE}


class Github(ReviewsGh):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def gh(self, *args):
        if args[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(args, dict(self.rows, commits=[{"oid": HEAD}], files=[]))
        return super().gh(*args)


class HandoffSince(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.path = Path(".herdr-tracks/settings/commit_lint_since.json")
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(SETTING))

    def gate(self, when=OLD, source="comments", **fields):
        block = dict(GOOD, decisions=["落後 main，合併前要併入"])
        block.update(fields)
        row = {"author": {"login": "rev"}, "body": "審查\n```json\n" + json.dumps(block) + "\n```"}
        if when is not None:
            row["submittedAt" if source == "reviews" else "createdAt"] = when
        snap = lead_run.fetch_snapshot(Github({source: [row]}), "o/r", 12)
        return pr_gates.gate_handoff(snap, dict(pr_gates.DEFAULTS, require_handoff=True))

    def test_old_handoff_skips_evidence_only(self):
        for source in ("comments", "reviews"):
            with self.subTest(source=source):
                result = self.gate(source=source)
                self.assertEqual(result["status"], "pass", result["detail"])

    def test_from_cutoff_evidence_is_required(self):
        for source in ("comments", "reviews"):
            for when in (SINCE, NEW):
                with self.subTest(source=source, when=when):
                    result = self.gate(when, source)
                    self.assertEqual(result["status"], "fail")
                    self.assertIn("decisions[0]", result["detail"])
                    self.assertEqual(self.gate(when, source, decisions=[])["status"], "pass")

    def test_old_handoff_still_checks_schema(self):
        for key, value in (("issue", "7"), ("head_sha", "oops"), ("role", "unknown"), ("status", "unknown")):
            with self.subTest(key=key):
                result = self.gate(**{key: value})
                self.assertEqual(result["status"], "fail")
                self.assertIn(key, result["detail"])
                self.assertNotIn("decisions[0]", result["detail"])

    def test_unusable_time_explains_why_evidence_is_required(self):
        future = "2999-01-01T00:00:00Z"
        missing = "缺|沒有|找不到|未設定|不存在|missing|無法|未記錄"
        invalid = "格式|解析|無效|錯誤|損毀|invalid|malformed|損壞"
        later = "未來|晚於|超前|超過|future"
        for setting, when, reason in (
            (None, OLD, missing),
            ("{", OLD, invalid + "|讀取|JSON"),
            ({"version": 1, "shas": [HEAD]}, OLD, missing + "|舊版|版本|更新"),
            (dict(SETTING, since="broken"), OLD, invalid),
            (dict(SETTING, since=future), OLD, later),
            (SETTING, None, missing),
            (SETTING, "broken", invalid),
            (SETTING, future, later),
        ):
            with self.subTest(setting=setting, when=when):
                if setting is None:
                    self.path.unlink()
                elif isinstance(setting, str):
                    self.path.write_text(setting)
                else:
                    self.path.write_text(json.dumps(setting))
                result = self.gate(when)
                self.assertEqual(result["status"], "fail")
                self.assertIn("decisions[0]", result["detail"])
                self.assertRegex(result["detail"].replace("缺少可定位的根據", ""), reason)

    def gate_bodies(self, *entries):
        rows = {"comments": [], "reviews": []}
        for source, when, author, body in entries:
            stamp = {} if when is None else {"submittedAt" if source == "reviews" else "createdAt": when}
            rows[source].append(dict(stamp, author={"login": author}, body=body))
        snap = lead_run.fetch_snapshot(Github(rows), "o/r", 12)
        return pr_gates.gate_handoff(snap, dict(pr_gates.DEFAULTS, require_handoff=True))

    def body(self, prose="審查", **fields):
        return prose + "\n\n```json\n" + json.dumps(dict(GOOD, **fields), ensure_ascii=False) + "\n```"

    def test_each_handoff_is_judged_by_its_own_time(self):
        bad = self.body(decisions=["落後 main，合併前要併入"])
        for old, new in (("comments", "comments"), ("comments", "reviews"), ("reviews", "comments")):
            with self.subTest(old=old, new=new):
                mixed = self.gate_bodies((old, OLD, "rev", bad), (new, NEW, "tst", bad))
                self.assertEqual(mixed["status"], "fail")
                self.assertEqual(mixed["detail"].count("decisions[0]"), 1, mixed["detail"])
                clean = self.gate_bodies((old, OLD, "rev", bad), (new, NEW, "tst", self.body()))
                self.assertEqual(clean["status"], "pass", clean["detail"])
                repeated = self.gate_bodies((old, OLD, "rev", bad), (new, NEW, "rev", bad))
                self.assertEqual(repeated["status"], "fail")
                self.assertIn("decisions[0]", repeated["detail"])

    def test_old_handoff_skips_every_evidence_rule(self):
        for error, body in (
            ("blockers[0]", self.body(blockers=["等候確認"])),
            ("next含推測字眼", self.body(next="可能要重跑")),
            ("決定缺少可定位的根據", self.body("## 決定\n\n- 直接合併")),
        ):
            with self.subTest(error=error):
                new = self.gate_bodies(("comments", NEW, "rev", body))
                self.assertEqual(new["status"], "fail")
                self.assertIn(error, new["detail"])
                old = self.gate_bodies(("comments", OLD, "rev", body))
                self.assertEqual(old["status"], "pass", old["detail"])

    def test_old_handoff_still_requires_the_exact_fields(self):
        block = dict(GOOD, decisions=["落後 main，合併前要併入"])
        missing = {k: v for k, v in block.items() if k != "task_hash"}
        for error, data in (("缺少欄位 task_hash", missing), ("未知欄位 axis", dict(block, axis="spec"))):
            with self.subTest(error=error):
                body = "審查\n\n```json\n" + json.dumps(data, ensure_ascii=False) + "\n```"
                result = self.gate_bodies(("comments", OLD, "rev", body))
                self.assertEqual(result["status"], "fail")
                self.assertIn(error, result["detail"])
                self.assertNotIn("decisions[0]", result["detail"])

    def test_damaged_cutoff_or_review_time_only_blocks_missing_evidence(self):
        reason = "缺|沒有|找不到|未設定|不存在|無法|未記錄|格式|解析|無效|錯誤|損毀|損壞|missing|invalid|malformed"
        no_since = {k: v for k, v in SETTING.items() if k != "since"}
        for setting, source, when in (
            ([], "comments", OLD),
            (no_since, "comments", OLD),
            (dict(SETTING, since=None), "comments", OLD),
            (dict(SETTING, since=20200102), "comments", OLD),
            (SETTING, "reviews", None),
            (SETTING, "reviews", "broken"),
        ):
            with self.subTest(setting=setting, source=source, when=when):
                self.path.write_text(json.dumps(setting))
                clean = self.gate(when, source, decisions=[])
                self.assertEqual(clean["status"], "pass", clean["detail"])
                result = self.gate(when, source)
                self.assertEqual(result["status"], "fail")
                self.assertIn("decisions[0]", result["detail"])
                self.assertRegex(result["detail"].replace("缺少可定位的根據", ""), reason)
