import json
import os
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401
import lead_io  # noqa: E402
import report  # noqa: E402

SECRET = "tok-SECRET-123"
REPO = "org/repo"
ISSUE_QUERIES = {"body": ".body", "labels": "[.labels[].name]",
                 "comments": "[.comments[] | {author: .author.login, body: .body, url: .url}]"}


def combined_fields(cmd):
    if cmd[1:3] != ["issue", "view"] or "--json" not in cmd:
        return []
    fields = cmd[cmd.index("--json") + 1].split(",")
    return fields if len(fields) > 1 else []


def _raw_field(field, out):
    if field not in ("labels", "comments"):
        return out
    try:
        rows = json.loads(out)
    except ValueError:
        return []
    if not isinstance(rows, list):
        return rows
    if field == "labels":
        return [{"name": row} for row in rows if isinstance(row, str)]
    rows = [{"author": "", "body": row} if isinstance(row, str) else row for row in rows]
    return [dict(row, author={"login": row.get("author") or ""}) for row in rows]


def issue_views(run):
    def forge(cmd, env=None, **kw):
        fields = combined_fields(cmd)
        if not fields:
            return run(cmd, env, **kw)
        view = {}
        for field in fields:
            single = [*cmd[:cmd.index("--json") + 1], field, "--jq", ISSUE_QUERIES.get(field, f".{field}")]
            rc, out = run(single, env, **kw)
            if rc:
                return rc, out
            view[field] = _raw_field(field, out)
        return 0, json.dumps(view)
    return forge


class FakeRun:
    def __init__(self, user="lead-acct", token=SECRET):
        self.calls = []
        self.rules = []
        self.user, self.token = user, token

    def on(self, *prefix, rc=0, out="", seq=None):
        self.rules.append({"prefix": list(prefix), "rc": rc, "out": out, "seq": list(seq) if seq else None})

    def __call__(self, cmd, env=None, stdin=None):
        self.calls.append((list(cmd), (env or {}).get("GH_TOKEN")))
        return issue_views(self.reply)(cmd)

    def reply(self, cmd, env=None):
        if cmd[:3] == ["gh", "auth", "token"]:
            return (0, self.token) if cmd[-1] == self.user else (1, "no such account")
        if cmd[:2] == ["gh", "api"] and cmd[2] == "user":
            return 0, self.user
        for r in self.rules:
            if cmd[:len(r["prefix"])] == r["prefix"]:
                if r["seq"] is not None:
                    item = r["seq"].pop(0) if len(r["seq"]) > 1 else r["seq"][0]
                    return item
                return r["rc"], r["out"]
        if cmd[:2] == ["gh", "api"] and cmd[2].startswith(f"repos/{REPO}/compare/"):
            return 0, '{"behind_by": 0}'
        if cmd[:3] == ["gh", "pr", "checks"]:
            return 1, "no checks reported on the 'feat/7-demo' branch"
        if cmd[:3] == ["gh", "issue", "view"] and cmd[-2:] == ["--json", "state"]:
            return 0, '{"state": "CLOSED"}'
        return 0, ""

    def cmds(self):
        return [c for c, _ in self.calls]


class FakeClock:
    def __init__(self):
        self.t = 0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def mk(run, **kw):
    clk = FakeClock()
    io = lead_io.LeadIO(REPO, "lead-acct", run=run, sleep=clk.sleep, clock=clk.now,
                        merge_timeout=60, poll_s=10, **kw)
    return io, clk


class AccountTest(unittest.TestCase):
    def test_token_injected_in_process_env_not_in_argv(self):
        r = FakeRun()
        io, _ = mk(r)
        io.add_label(7, "needs-decision")
        gh_calls = [(c, t) for c, t in r.calls if c[:3] != ["gh", "auth", "token"]]
        self.assertTrue(gh_calls)
        for cmd, tok in gh_calls:
            self.assertEqual(tok, SECRET)
            self.assertNotIn(SECRET, " ".join(cmd))

    def test_never_uses_auth_switch(self):
        r = FakeRun()
        io, _ = mk(r)
        io.add_label(7, "needs-decision")
        self.assertFalse([c for c in r.cmds() if c[:3] == ["gh", "auth", "switch"]])

    def test_unknown_account_raises(self):
        r = FakeRun(user="someone-else")
        io, _ = mk(r)
        with self.assertRaises(lead_io.AccountError):
            io.add_label(7, "needs-decision")

    def test_account_mismatch_raises(self):
        r = FakeRun()
        r.user = "lead-acct"
        orig = r.__call__

        def mismatch(cmd, env=None):
            if cmd[:3] == ["gh", "api", "user"]:
                return 0, "another-login"
            return orig(cmd, env)
        io = lead_io.LeadIO(REPO, "lead-acct", run=mismatch)
        with self.assertRaises(lead_io.AccountError) as cm:
            io.add_label(7, "needs-decision")
        self.assertNotIn(SECRET, str(cm.exception))


class LabelTest(unittest.TestCase):
    def test_label_added(self):
        r = FakeRun()
        io, _ = mk(r)
        io.add_label(7, "needs-decision")
        self.assertIn(["gh", "issue", "edit", "7", "-R", REPO, "--add-label", "needs-decision"], r.cmds())

    def test_missing_label_is_created_then_retried(self):
        r = FakeRun()
        r.on("gh", "issue", "edit", seq=[(1, "label 'needs-decision' not found"), (0, "")])
        io, _ = mk(r)
        io.add_label(7, "needs-decision")
        creates = [c for c in r.cmds() if c[:3] == ["gh", "label", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertEqual(len([c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]]), 2)

    def test_label_already_exists_is_not_an_error(self):
        r = FakeRun()
        r.on("gh", "issue", "edit", seq=[(1, "label 'needs-decision' not found"), (0, "")])
        r.on("gh", "label", "create", rc=1, out="label with name needs-decision already exists")
        io, _ = mk(r)
        io.add_label(7, "needs-decision")

    def test_other_edit_failure_raises(self):
        r = FakeRun()
        r.on("gh", "issue", "edit", rc=1, out="HTTP 403")
        io, _ = mk(r)
        with self.assertRaises(lead_io.GhError):
            io.add_label(7, "needs-decision")


class StatusLabelTest(unittest.TestCase):
    def run_with(self, present, label):
        r = FakeRun()
        r.on("gh", "issue", "view", out=json.dumps(present))
        io, _ = mk(r)
        note = io.add_label(7, label)
        edits = [c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]]
        return r, note, edits

    def test_needs_triage_is_removed_in_the_same_edit(self):
        _, _, edits = self.run_with(["bug", "needs-triage"], "needs-decision")
        self.assertEqual(edits, [["gh", "issue", "edit", "7", "-R", REPO, "--add-label", "needs-decision",
                                  "--remove-label", "needs-triage"]])

    def test_second_status_label_replaces_the_first_with_a_reason(self):
        _, note, edits = self.run_with(["needs-decision"], "needs-info")
        self.assertEqual(len(edits), 1)
        self.assertIn("--remove-label", edits[0])
        self.assertEqual(edits[0][edits[0].index("--remove-label") + 1], "needs-decision")
        self.assertIn("同一 issue 只留一個狀態標籤", note)
        self.assertIn("needs-decision", note)

    def test_legacy_label_is_removed_when_a_new_status_is_applied(self):
        _, _, edits = self.run_with([report.LEGACY_LABELS[0], "bug"], "ready-for-human")
        self.assertIn(report.LEGACY_LABELS[0], edits[0])
        self.assertNotIn("bug", edits[0])

    def test_only_present_labels_are_removed(self):
        _, _, edits = self.run_with(["bug"], "needs-info")
        self.assertNotIn("--remove-label", edits[0])

    def test_already_holding_the_label_changes_nothing(self):
        _, note, edits = self.run_with(["needs-info"], "needs-info")
        self.assertEqual(edits, [])
        self.assertEqual(note, "")

    def test_the_legacy_label_counts_as_needs_decision(self):
        _, _, edits = self.run_with([report.LEGACY_LABELS[0]], "needs-decision")
        self.assertEqual(edits, [])

    def test_triage_is_never_applied_over_a_decision_state(self):
        r = FakeRun()
        r.on("gh", "issue", "view", out=json.dumps(["needs-info"]))
        io, _ = mk(r)
        with self.assertRaises(ValueError) as cm:
            io.add_label(7, "needs-triage")
        self.assertIn("needs-info", str(cm.exception))
        self.assertFalse([c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]])

    def test_the_legacy_label_can_no_longer_be_applied(self):
        r = FakeRun()
        io, _ = mk(r)
        with self.assertRaises(ValueError):
            io.add_label(7, report.LEGACY_LABELS[0])
        self.assertFalse([c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]])

    def test_label_read_failure_does_not_add_blindly(self):
        r = FakeRun()
        r.on("gh", "issue", "view", rc=1, out="HTTP 500")
        io, _ = mk(r)
        with self.assertRaises(lead_io.GhError):
            io.add_label(7, "needs-info")
        self.assertFalse([c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]])

    def test_non_status_labels_are_untouched(self):
        r = FakeRun()
        io, _ = mk(r)
        io.add_label(7, "research")
        self.assertEqual([c for c in r.cmds() if c[:3] == ["gh", "issue", "view"]], [])


class SingleEntryPointTest(unittest.TestCase):
    def test_only_lead_io_adds_labels(self):
        import _paths
        offenders = []
        for name, path in _paths.code_files():
            if name != "lead_io.py":
                with open(path, encoding="utf-8") as fh:
                    if "--add-label" in fh.read():
                        offenders.append(name)
        self.assertEqual(offenders, [])


class CommentTest(unittest.TestCase):
    def test_comment_uses_body_file_and_returns_url(self):
        r = FakeRun()
        r.on("gh", "issue", "comment", out="https://example.invalid/org/repo/issues/7#issuecomment-5")
        io, _ = mk(r)
        url = io.comment(7, "內容")
        self.assertEqual(url, "https://example.invalid/org/repo/issues/7#issuecomment-5")
        cmd = [c for c in r.cmds() if c[:3] == ["gh", "issue", "comment"]][0]
        self.assertIn("--body-file", cmd)
        self.assertNotIn("內容", " ".join(cmd))
        self.assertFalse(os.path.exists(cmd[cmd.index("--body-file") + 1]))

    def test_comment_failure_raises(self):
        r = FakeRun()
        r.on("gh", "issue", "comment", rc=1, out="boom")
        io, _ = mk(r)
        with self.assertRaises(lead_io.GhError):
            io.comment(7, "x")


FULL = "abc1234def" + "0" * 30


def bind(pr=12, sha=FULL):
    return {"repo": REPO, "pr": pr, "base": "agent", "head_sha": sha}


def open_view(sha=FULL):
    return 0, json.dumps({"state": "OPEN", "baseRefName": "agent", "headRefOid": sha})


class MergeTest(unittest.TestCase):
    PRS = '[{"number": 12, "body": "Closes #7", "headRefOid": "%s"}]' % FULL

    def base(self):
        r = FakeRun()
        r.on("gh", "pr", "list", out=self.PRS)
        return r

    def test_merge_uses_merge_commit_and_waits_for_merged(self):
        r = self.base()
        r.on("gh", "pr", "view", seq=[open_view(), open_view(), open_view(),
                                      (0, json.dumps({"state": "MERGED", "headRefOid": FULL}))])
        io, _ = mk(r)
        res = io.merge(7, bind())
        self.assertEqual(res["pr"], 12)
        self.assertEqual(res["head_sha"], FULL[:12])
        m = [c for c in r.cmds() if c[:3] == ["gh", "pr", "merge"]][0]
        self.assertIn("--merge", m)
        self.assertNotIn("--admin", m)
        self.assertNotIn("--squash", m)
        self.assertNotIn("--rebase", m)

    def test_merge_timeout_raises(self):
        r = self.base()
        r.on("gh", "pr", "view", seq=[open_view()])
        io, _ = mk(r)
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, bind())
        self.assertIn("逾時", str(cm.exception))

    def test_queue_failure_closed_pr_raises(self):
        r = self.base()
        r.on("gh", "pr", "view", seq=[open_view(), (0, '{"state": "CLOSED"}')])
        io, _ = mk(r)
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, bind())
        self.assertIn("未合併", str(cm.exception))

    def test_merge_command_rejected_raises(self):
        r = self.base()
        r.on("gh", "pr", "merge", rc=1, out="Pull request is not mergeable")
        r.on("gh", "pr", "view", seq=[open_view()])
        io, _ = mk(r)
        with self.assertRaises(lead_io.MergeError):
            io.merge(7, bind())

    def test_no_matching_pr_raises(self):
        r = FakeRun()
        r.on("gh", "pr", "list", out='[{"number": 3, "body": "Closes #70", "headRefOid": "x"}]')
        io, _ = mk(r)
        with self.assertRaises(lead_io.MergeError):
            io.merge(7, bind())

    def test_pr_found_by_refs_or_closes(self):
        r = FakeRun()
        r.on("gh", "pr", "list", out='[{"number": 5, "body": "Refs #7", "headRefOid": "%s"}]' % FULL)
        r.on("gh", "pr", "view", seq=[open_view(), (0, json.dumps({"state": "MERGED", "headRefOid": FULL}))])
        io, _ = mk(r)
        self.assertEqual(io.merge(7, bind(pr=5))["pr"], 5)


class BodyAndUrlTest(unittest.TestCase):
    def test_issue_url(self):
        io, _ = mk(FakeRun())
        self.assertEqual(io.issue_url(7), "https://github.com/org/repo/issues/7")

    def test_issue_body_reads_via_gh(self):
        r = FakeRun()
        r.on("gh", "issue", "view", out="## Test seams\n- x")
        io, _ = mk(r)
        self.assertEqual(io.issue_body(7), "## Test seams\n- x")


class PublicGhTest(unittest.TestCase):
    def test_gh_returns_output_with_explicit_account(self):
        r = FakeRun()
        r.on("gh", "pr", "view", out='{"title":"t"}')
        io, _ = mk(r)
        self.assertEqual(io.gh("pr", "view", "5", "--json", "title"), '{"title":"t"}')
        self.assertTrue(all(tok == SECRET for c, tok in r.calls if c[:3] != ["gh", "auth", "token"]))


class DecisionTest(unittest.TestCase):
    def test_record_decision_posts_comment_with_marker(self):
        r = FakeRun()
        r.on("gh", "issue", "comment", out="https://example.invalid/c")
        io, _ = mk(r)
        io.record_decision(7, {"kind": "approve", "summary": "批准單次例外"})
        self.assertTrue([c for c in r.cmds() if c[:3] == ["gh", "issue", "comment"]])

    def test_record_decision_rejects_kind_lead_cannot_decide(self):
        io, _ = mk(FakeRun())
        with self.assertRaises(ValueError):
            io.record_decision(7, {"kind": "scope_change", "summary": "放寬範圍"})


class NoNotifyTest(unittest.TestCase):
    def test_no_notify_and_box_writes_nothing(self):
        box = _paths.tmpdir()
        io, _ = mk(FakeRun(), box=box)
        self.assertFalse(hasattr(io, "notify"))
        self.assertEqual(os.listdir(box), [])


class DelegateTest(unittest.TestCase):
    def test_verify_fix_cleanup_delegate_to_injected_callables(self):
        seen = []
        io, _ = mk(FakeRun(), verifier=lambda n: seen.append(("v", n)) or {"gates_ok": True, "review": "pass"},
                   fixer=lambda n, f: seen.append(("f", n, f)),
                   cleaner=lambda n: seen.append(("c", n)))
        self.assertEqual(io.verify(7)["review"], "pass")
        io.fix(7, "x")
        io.cleanup(7)
        self.assertEqual(seen, [("v", 7), ("f", 7, "x"), ("c", 7)])

    def test_missing_verifier_raises(self):
        io, _ = mk(FakeRun())
        with self.assertRaises(NotImplementedError):
            io.verify(7)


class CleanupArgsTest(unittest.TestCase):
    def test_cleanup_argv_has_execute_account_and_remote_worktree(self):
        argv = lead_io.cleanup_argv(7, 12, "org/repo", "admin-acct", "<ws>", "feat/7-x", "<tools>/prune.sh",
                                    tools_dir="<tools>", machine="Win", ssh_target="<user>@<host>",
                                    remote_box="work\\.box", remote_worktree="work\\p_ws\\.worktree\\feat-7-x")
        self.assertIn("--execute", argv)
        self.assertEqual(argv[argv.index("--gh-user") + 1], "admin-acct")
        self.assertEqual(argv[argv.index("--remote-worktree") + 1], "work\\p_ws\\.worktree\\feat-7-x")
        self.assertNotIn("GH_TOKEN", " ".join(argv))


if __name__ == "__main__":
    unittest.main()
