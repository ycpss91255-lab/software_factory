"""分支保護與 merge queue 預檢檢查整合分支，不寫死 main（#404）。

經由 preflight.collect 驗證：整合分支取自設定檔 [workspace] default_branch，沒設定時取 repo 的預設分支；
整合分支規則完整、main 沒有規則時預檢通過；整合分支缺 merge_queue、non_fast_forward、pull_request 皆失敗。"""
import json
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402

ONLY_MERGE = {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
FULL = [{"type": "deletion"}, {"type": "non_fast_forward"},
        {"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge"]}},
        {"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}]
FORGE = {"type": "github", "host": "github.com", "repo": "o/r", "accounts": {"admin": "bob"}}


def make_run(rules, default="agent"):
    """rules：分支 → GET rules/branches/<分支> 的結果；沒列出的分支沒有規則。default：repo 的預設分支（None 代表查不到）。"""
    def run(cmd, timeout=15, env=None):
        if cmd[:3] == ["gh", "auth", "token"]:
            return 0, "tok", ""
        if cmd[:3] == ["gh", "repo", "view"] and "defaultBranchRef" in cmd:
            return (0, default, "") if default else (1, "", "denied")
        if cmd == ["gh", "api", "repos/o/r"]:
            return 0, json.dumps(ONLY_MERGE), ""
        if cmd[:2] == ["gh", "api"] and cmd[2].startswith("repos/o/r/rules/branches/"):
            return 0, json.dumps(rules.get(cmd[2].rsplit("/", 1)[-1], [])), ""
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/protection"):
            return 1, "", "Branch not protected"
        return 0, "", ""
    return run


def rows_of(rules, default="agent", workspace=None):
    cfg = {"forge": FORGE, **({"workspace": workspace} if workspace else {})}
    with tempfile.TemporaryDirectory() as d:
        rows = preflight.collect(cfg, run=make_run(rules, default), which=lambda c: "/bin/" + c, scan_root=d,
                                 sleep=lambda s: None)
    return {r[1]: r for r in rows}


def without(t):
    return [r for r in FULL if r["type"] != t]


PROTECT = "agent 受保護：需 PR、禁 force push"
QUEUE = "agent 走 merge queue（merge commit）"


class IntegrationBranchTest(unittest.TestCase):
    def test_full_rules_on_integration_branch_pass_without_main_rules(self):
        r = rows_of({"agent": FULL})
        self.assertTrue(r[PROTECT][0], r.get(PROTECT))
        self.assertTrue(r[QUEUE][0], r.get(QUEUE))
        self.assertFalse([n for n in r if n.startswith("main ")], "不應再檢查 main")

    def test_config_default_branch_wins_over_repo_default(self):
        r = rows_of({"agent": FULL}, default="main", workspace={"default_branch": "agent"})
        self.assertTrue(r[PROTECT][0])
        self.assertTrue(r[QUEUE][0])

    def test_missing_merge_queue_fails_and_names_branch(self):
        r = rows_of({"agent": without("merge_queue")})[QUEUE]
        self.assertFalse(r[0])
        self.assertIn("merge_queue", r[2])
        self.assertIn("agent", r[3])

    def test_missing_non_fast_forward_fails(self):
        r = rows_of({"agent": without("non_fast_forward")})[PROTECT]
        self.assertFalse(r[0])
        self.assertIn("non_fast_forward", r[2])
        self.assertIn("agent", r[3])

    def test_missing_pull_request_fails(self):
        r = rows_of({"agent": without("pull_request")})[PROTECT]
        self.assertFalse(r[0])
        self.assertIn("pull_request", r[2])

    def test_rules_only_on_main_do_not_satisfy_integration_branch(self):
        r = rows_of({"main": FULL})
        self.assertFalse(r[PROTECT][0])
        self.assertFalse(r[QUEUE][0])

    def test_unresolvable_integration_branch_fails_instead_of_checking_main(self):
        r = rows_of({"main": FULL}, default=None)
        self.assertFalse([n for n in r if n.startswith("main ")], "查不到整合分支時不得退回 main")
        bad = [x for x in r.values() if "整合分支" in x[1]]
        self.assertTrue(bad, "應有整合分支無法判定的列")
        self.assertFalse(any(x[0] for x in bad))
        self.assertIn("default_branch", bad[0][3])


if __name__ == "__main__":
    unittest.main()
