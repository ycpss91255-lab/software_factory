import json
import unittest
from urllib.parse import parse_qs, urlsplit

import _paths
import lead_io
import lead_run
import test_lead_run as fixture


class Pull:
    def __init__(self, count=106):
        self.ids = [f"{n:07x}" + "a" * 33 for n in range(1, count + 1)]
        self.head = self.ids[-1]
        self.messages = dict.fromkeys(self.ids, "docs(x): 更新文件（#7）")
        self.rows = {
            "commits": [{"oid": sha} for sha in self.ids],
            "files": [{"path": f"{n}/README.md", "additions": 1, "deletions": 0} for n in range(103)],
            "comments": [],
            "reviews": [],
        }
        self.totals = {k: len(v) for k, v in self.rows.items()}
        self.broken = None
        self.commit_files = {}
        self.diff = ""

    def gh(self, *args):
        meta = dict(title="demo", body=fixture.GOOD_BODY, headRefOid=self.head,
                    changedFiles=self.totals["files"])
        if args[:2] == ("pr", "view"):
            return json.dumps(dict(meta, **{k: v[:100] for k, v in self.rows.items()}))
        if args[:2] == ("pr", "diff"):
            return self.diff
        if "graphql" in args:
            pages = []
            for offset in range(0, max(map(len, self.rows.values())), 100):
                node = meta.copy()
                for key, rows in self.rows.items():
                    batch = rows[offset:offset + 100]
                    if key == "commits":
                        batch = [dict(commit=r) for r in batch]
                    info = dict(hasNextPage=len(rows) > offset + 100, endCursor=f"cursor{offset + 100}")
                    node[key] = dict(totalCount=self.totals[key], nodes=batch, pageInfo=info)
                pages.append(dict(data=dict(repository=dict(pullRequest=node))))
            page = next((i for i in range(1, len(pages)) if f"cursor{i * 100}" in str(args)), 0)
            if self.broken and self.broken in str(args) and ("--paginate" in args or page):
                raise lead_io.GhError("HTTP 422 page 2")
            if "--paginate" in args:
                return json.dumps(pages) if "--slurp" in args else "\n".join(map(json.dumps, pages))
            return json.dumps(pages[page])
        url = urlsplit(next(a for a in args if "repos/o/r/" in a))
        key = url.path.split("/")[-1]
        if "/contents/" in url.path:
            if parse_qs(url.query).get("ref") != [self.head]:
                raise lead_io.GhError("not found")
            return "value = 1\n"
        if key in self.messages:
            files = self.commit_files.get(key, [])[:3000]
            query = parse_qs(url.query)
            size = int(query.get("per_page", [300])[0])
            page = int(query.get("page", [1])[0])

            def detail(batch):
                return dict(commit=dict(message=self.messages[key]), files=batch)

            if "--paginate" in args:
                pages = [detail(files[i:i + size]) for i in range(0, max(1, len(files)), size)]
                return json.dumps(pages) if "--slurp" in args else "\n".join(map(json.dumps, pages))
            return json.dumps(detail(files[(page - 1) * size:page * size]))
        if key == "12":
            return json.dumps(dict(title="demo", body=fixture.GOOD_BODY, head=dict(sha=self.head),
                                   commits=self.totals["commits"], changed_files=self.totals["files"],
                                   comments=self.totals["comments"], review_comments=0))
        rows = self.rows[key]
        if key == "commits":
            rows = [dict(sha=r["oid"], commit=dict(message=self.messages[r["oid"]])) for r in rows]
        if key == "files":
            rows = [dict(filename=r["path"], additions=1, deletions=0) for r in rows]
        query = parse_qs(url.query)
        size = int(query.get("per_page", [30])[0])
        page = int(query.get("page", [1])[0])
        pages = [rows[i:i + size] for i in range(0, len(rows), size)]
        if key == self.broken and ("--paginate" in args or page > 1):
            raise lead_io.GhError("HTTP 422 page 2")
        if "--paginate" in args:
            return json.dumps(pages) if "--slurp" in args else "\n".join(map(json.dumps, pages))
        return json.dumps(pages[page - 1] if page <= len(pages) else [])

    def gate(self, name):
        snapshot = lead_run.fetch_snapshot(self, "o/r", 12)
        return next(g for g in lead_run.pr_gates.evaluate(snapshot) if g["name"] == name)


def check_report(case, report, key, read, total, head):
    case.assertIn(key, report)
    case.assertRegex(report, rf"已讀\s*{read}(?!\d).*?(?:/|總數|共)\s*{total}(?!\d)")
    case.assertRegex(report, rf"(?:差額?|缺少?)\s*{abs(total - read)}(?!\d)")
    case.assertIn(head[:7], report)


class CompletePull(unittest.TestCase):
    def test_refactor_changes_test_on_second_page(self):
        pr = Pull(1)
        pr.messages[pr.head] = "refactor(x): 整理（REFACTOR）（#7）"
        pr.commit_files[pr.head] = [dict(filename=f"src/{i}.py") for i in range(300)]
        pr.commit_files[pr.head].append(dict(filename="tests/test_late.py"))
        result = pr.gate("refactor_no_test_change")
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("tests/test_late.py", result["detail"])

    def test_late_green_and_new_source(self):
        pr = Pull()
        pr.messages[pr.ids[0]] = "test(x): red — 新功能（#7）"
        pr.messages[pr.ids[103]] = "feat(x): 新功能（#7）\n\nRed: " + pr.ids[0]
        pr.rows["files"][0]["path"] = "old.py"
        pr.rows["files"][-1]["path"] = "new.py"
        pr.diff = "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+value = 1\n"
        for name in ("commit_chain", "no_functional_comments"):
            with self.subTest(gate=name):
                result = pr.gate(name)
                self.assertEqual(result["status"], "pass", result)

    def test_late_invalid_commit(self):
        pr = Pull()
        pr.messages[pr.ids[102]] = "Merge invalid"
        result = pr.gate("commit_messages")
        self.assertEqual(result["status"], "fail", result)
        self.assertIn(pr.ids[102][:7], result["detail"])

    def test_late_code_without_red(self):
        pr = Pull()
        pr.rows["files"][-1]["path"] = "uncovered.py"
        result = pr.gate("commit_chain")
        self.assertEqual(result["status"], "fail", result)


class IncompletePull(unittest.TestCase):
    def stopped(self, pr):
        runner, _, _ = fixture.make(_paths.tmpdir(), drive=fixture.VerifyTest().happy_drive())
        runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
        result = runner.verify(7)
        self.assertEqual(result.get("reason"), "unrecoverable", result)
        self.assertNotIn("gates_ok", result)
        return result["blocker"]

    def test_missing_rows(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = Pull()
                if key in ("comments", "reviews"):
                    pr.rows[key] = [dict(body="紀錄", author=dict(login="rev")) for _ in range(100)]
                pr.totals[key] = len(pr.rows[key]) + 8
                self.assertRegex(self.stopped(pr), r"(?<!\d)8(?!\d)")

    def test_commit_limit(self):
        pr = Pull(250)
        pr.totals["commits"] = 267
        pr.head = "b" * 40
        self.assertRegex(self.stopped(pr), r"(?<!\d)17(?!\d)")

    def test_partial_violation_is_not_a_gate_verdict(self):
        pr = Pull()
        pr.messages[pr.ids[0]] = "Merge invalid"
        pr.totals["files"] += 9
        self.assertRegex(self.stopped(pr), r"(?<!\d)9(?!\d)")

    def test_changed_head_with_equal_counts(self):
        pr = Pull()
        pr.head = "b" * 40
        report = self.stopped(pr)
        self.assertRegex(report, r"(?i)head|末筆|最後|版本")
        check_report(self, report, "commits", 106, 106, pr.head)

    def test_page_failure(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = Pull()
                if key in ("comments", "reviews"):
                    pr.rows[key] = [dict(body="紀錄", author=dict(login="rev")) for _ in range(107)]
                    pr.totals[key] = 107
                pr.broken = key
                report = self.stopped(pr)
                self.assertRegex(report, "422|page 2|分頁")
                check_report(self, report, key, 100, pr.totals[key], pr.head)
