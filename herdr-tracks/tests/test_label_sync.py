"""補建標籤腳本（#237）：只新增、不修改；描述與顏色取自 base；預設 dry-run。全部用假 gh，不連 GitHub。"""
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import label_sync  # noqa: E402

BASE = "org/base"
TARGET = "org/target"
BASE_LABELS = [
    {"name": "bug", "description": "Something isn't working", "color": "d73a4a"},
    {"name": "wontfix", "description": "This will not be worked on", "color": "ffffff"},
    {"name": "needs-triage", "description": "Maintainer needs to evaluate this issue", "color": "fbca04"},
    {"name": "needs-info", "description": "Waiting on reporter for more information", "color": "d876e3"},
    {"name": "ready-for-human", "description": "Requires human implementation", "color": "1D76DB"},
    {"name": "needs-decision", "description": "Waiting on a maintainer decision", "color": "006b75"},
]
TARGET_LABELS = [{"name": "bug", "description": "A defect in shipped behaviour", "color": "d73a4a"}]


class FakeGh:
    def __init__(self, target=TARGET_LABELS, base=BASE_LABELS, fail_create=()):
        self.calls, self.target, self.base, self.fail_create = [], list(target), base, set(fail_create)

    def __call__(self, cmd, env=None):
        self.calls.append((list(cmd), (env or {}).get("GH_TOKEN")))
        if cmd[:3] == ["gh", "auth", "token"]:
            return 0, "tok-123"
        if cmd[:3] == ["gh", "label", "list"]:
            data = self.base if cmd[cmd.index("-R") + 1] == BASE else self.target
            return 0, json.dumps(data)
        if cmd[:3] == ["gh", "label", "create"]:
            if cmd[3] in self.fail_create:
                return 1, "HTTP 403"
            self.target.append({"name": cmd[3]})
            return 0, ""
        return 1, "unexpected"

    def creates(self):
        return [c for c, _ in self.calls if c[:3] == ["gh", "label", "create"]]


def sync(gh, **kw):
    return label_sync.sync(BASE, TARGET, run=gh, user="admin-acct", **kw)


class PlanTest(unittest.TestCase):
    def test_required_names_are_the_five_labels(self):
        self.assertEqual(set(label_sync.REQUIRED),
                         {"needs-decision", "needs-info", "ready-for-human", "needs-triage", "wontfix"})

    def test_dry_run_is_the_default_and_creates_nothing(self):
        gh = FakeGh()
        res = sync(gh)
        self.assertEqual(gh.creates(), [])
        self.assertEqual(sorted(a["name"] for a in res["create"]), sorted(label_sync.REQUIRED))
        self.assertFalse(res["applied"])

    def test_existing_labels_are_never_touched(self):
        gh = FakeGh(target=TARGET_LABELS + [{"name": "wontfix", "description": "mine", "color": "000000"}])
        res = sync(gh, apply=True)
        self.assertNotIn("wontfix", [c[3] for c in gh.creates()])
        self.assertEqual(res["exists"], ["wontfix"])

    def test_description_and_color_come_from_base(self):
        gh = FakeGh()
        sync(gh, apply=True)
        cmd = next(c for c in gh.creates() if c[3] == "needs-info")
        self.assertEqual(cmd[cmd.index("--description") + 1], "Waiting on reporter for more information")
        self.assertEqual(cmd[cmd.index("--color") + 1], "d876e3")
        self.assertEqual(cmd[cmd.index("-R") + 1], TARGET)

    def test_force_is_never_used_and_only_list_and_create_run(self):
        gh = FakeGh()
        sync(gh, apply=True)
        for cmd, _ in gh.calls:
            self.assertNotIn("--force", cmd)
            self.assertIn(cmd[:3], (["gh", "label", "list"], ["gh", "label", "create"], ["gh", "auth", "token"]))

    def test_token_goes_in_env_not_argv(self):
        gh = FakeGh()
        sync(gh, apply=True)
        tokened = [(c, t) for c, t in gh.calls if c[:2] == ["gh", "label"]]
        self.assertTrue(all(t == "tok-123" for _, t in tokened))
        self.assertFalse(any("tok-123" in " ".join(c) for c, _ in gh.calls))
        self.assertFalse([c for c, _ in gh.calls if c[:3] == ["gh", "auth", "switch"]])

    def test_label_missing_in_base_is_an_error_not_invented(self):
        gh = FakeGh(base=[b for b in BASE_LABELS if b["name"] != "wontfix"])
        res = sync(gh, apply=True)
        self.assertEqual(res["missing_in_base"], ["wontfix"])
        self.assertNotIn("wontfix", [c[3] for c in gh.creates()])

    def test_create_failure_is_reported_and_others_continue(self):
        gh = FakeGh(fail_create={"needs-info"})
        res = sync(gh, apply=True)
        self.assertEqual([f["name"] for f in res["failed"]], ["needs-info"])
        self.assertIn("needs-decision", [c[3] for c in gh.creates()])

    def test_rerun_after_apply_is_a_no_op(self):
        gh = FakeGh()
        sync(gh, apply=True)
        before = len(gh.creates())
        res = sync(gh, apply=True)
        self.assertEqual(len(gh.creates()), before)
        self.assertEqual(res["create"], [])


def cli(argv, gh):
    with redirect_stdout(StringIO()):
        return label_sync.main(argv, run=gh)


class CliTest(unittest.TestCase):
    def test_cli_defaults_to_dry_run(self):
        gh = FakeGh()
        rc = cli(["--source", BASE, "--target", TARGET, "--user", "admin-acct"], gh)
        self.assertEqual(rc, 0)
        self.assertEqual(gh.creates(), [])

    def test_cli_apply_creates(self):
        gh = FakeGh()
        rc = cli(["--source", BASE, "--target", TARGET, "--user", "admin-acct", "--apply"], gh)
        self.assertEqual(rc, 0)
        self.assertEqual(len(gh.creates()), 5)

    def test_cli_exit_2_when_a_create_fails(self):
        gh = FakeGh(fail_create={"wontfix"})
        rc = cli(["--source", BASE, "--target", TARGET, "--user", "admin-acct", "--apply"], gh)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
