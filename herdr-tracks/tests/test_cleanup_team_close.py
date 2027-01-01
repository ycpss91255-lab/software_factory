import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
import team_layout  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from test_cleanup import PRUNE, agent, cmds, mkplan, tab  # noqa: E402
from test_cleanup_closed import FakeGit  # noqa: E402

LAYOUT = "team-7.layout.json"


class NoPrTest(unittest.TestCase):
    def test_none_without_flag_is_refused_and_says_no_pr(self):
        p = mkplan(pr_state="NONE")
        self.assertFalse(p["allowed"])
        self.assertIn("尚無 PR", p["reason"])
        self.assertEqual(p["items"], [])

    def test_none_with_flag_is_allowed_and_prune_gets_closed_unmerged(self):
        p = mkplan(pr_state="NONE", closed_unmerged=True)
        self.assertTrue(p["allowed"])
        self.assertIn(["bash", PRUNE, "<ws>", "--branch", "feat/7-demo", "--closed-unmerged"], cmds(p))

    def test_none_with_tip_problems_is_refused_and_explained(self):
        p = mkplan(pr_state="NONE", closed_unmerged=True, tip_problems=["本機 tip 不在遠端"])
        self.assertFalse(p["allowed"])
        self.assertIn("本機 tip 不在遠端", p["reason"])

    def test_no_local_branch_is_fine_when_there_is_no_pr(self):
        git = FakeGit(local="")
        self.assertEqual(cleanup.check_closed_unmerged("<ws>", "feat/7-demo", git, isdir=lambda p: False, no_pr=True), [])
        self.assertEqual(cleanup.check_closed_unmerged("<ws>", "feat/7-demo", git, isdir=lambda p: False), [])
        self.assertTrue(cleanup.check_closed_unmerged("<ws>", "feat/7-demo", git, isdir=lambda p: True))

    def test_unpushed_branch_without_pr_is_still_refused(self):
        probs = cleanup.check_closed_unmerged("<ws>", "feat/7-demo", FakeGit(remote=""), isdir=lambda p: False, no_pr=True)
        self.assertTrue(any("遠端" in x for x in probs))


class LayoutTableTest(unittest.TestCase):
    def test_layout_table_and_log_are_removed_with_the_team(self):
        p = mkplan(box="<box>", box_files=[LAYOUT, "team-7.layout.log", "team-70.layout.json", "i7-x.json"])
        item = [i for i in p["items"] if i["kind"] == "layout"]
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0]["id"], "<box>")

    def test_no_table_means_no_layout_item(self):
        p = mkplan(box="<box>", box_files=["team-70.layout.json", "team-77.layout.log"])
        self.assertEqual([i for i in p["items"] if i["kind"] == "layout"], [])

    def test_execute_deletes_only_this_issues_table(self):
        with tempfile.TemporaryDirectory() as box:
            for f in (LAYOUT, "team-7.layout.log", "team-70.layout.json"):
                open(os.path.join(box, f), "w").write("{}")
            p = mkplan(box=box, box_files=sorted(os.listdir(box)))
            res = cleanup.execute(p, lambda c: (0, ""), dry_run=False)
            self.assertEqual(sorted(os.listdir(box)), ["team-70.layout.json"])
            self.assertEqual([r["status"] for r in res["results"] if r["kind"] == "layout"], ["done"])

    def test_dry_run_keeps_the_table(self):
        with tempfile.TemporaryDirectory() as box:
            open(os.path.join(box, LAYOUT), "w").write("{}")
            p = mkplan(box=box, box_files=[LAYOUT])
            cleanup.execute(p, lambda c: (0, ""), dry_run=True)
            self.assertTrue(os.path.exists(os.path.join(box, LAYOUT)))

    def test_comment_lists_the_removed_table(self):
        res = {"results": [{"kind": "layout", "id": "<box>", "name": "team-7.layout.json", "status": "done", "output": ""}],
               "skipped": [], "residual": []}
        self.assertIn("位置表", cleanup.render_comment(7, 0, "", res, "<ws>"))


class PhaseTest(unittest.TestCase):
    def setUp(self):
        self.agents = [agent("i7-claude-lead", "w1:p1", "w1:t7"), agent("i7-codex-builder", "w1:p2", "w1:t7")]
        self.tabs = [tab("w1:t7", "i7", 2), tab("w1:t70", "i70"), tab("w1:t1", "worktool"), tab("w1:t8", "i7x")]

    def kinds(self, phase):
        p = mkplan(agents=self.agents, tabs=self.tabs, phase=phase, box="<box>", box_files=[LAYOUT])
        return {i["kind"] for i in p["items"]}

    def test_agents_phase_only_closes_tabs_and_panes(self):
        self.assertEqual(self.kinds("agents") - {"pane", "tab"}, set())
        self.assertIn("pane", self.kinds("agents"))

    def test_rest_phase_never_closes_tabs_or_panes(self):
        ks = self.kinds("rest")
        self.assertNotIn("pane", ks)
        self.assertNotIn("tab", ks)
        self.assertIn("worktree", ks)
        self.assertIn("layout", ks)

    def test_all_phase_is_the_old_behaviour(self):
        self.assertEqual(self.kinds("all"), {"pane", "worktree", "layout"})

    def test_lead_tab_and_foreign_named_tabs_are_never_closed(self):
        p = mkplan(agents=self.agents, tabs=self.tabs, closed_unmerged=True, pr_state="CLOSED")
        closed = [c for c in cmds(p) if c[1:3] in (["tab", "close"], ["pane", "close"])]
        self.assertEqual(closed, [["herdr", "pane", "close", "w1:p2"]])


class FakeEnv:
    def __init__(self, tmp, fail=(), pr_state="CLOSED"):
        self.h = FakeHerdr(fail=fail)
        self.calls, self.pr_state = [], pr_state
        _, root = self.h.add_tab("i7")
        self.h.add_agent("i7-claude-lead", root)
        _, out = self.h(["pane", "split", "--pane", root, "--direction", "right", "--ratio", "0.5"])
        self.builder = json.loads(out)["result"]["pane"]["pane_id"]
        self.h.add_agent("i7-codex-builder", self.builder)
        self.h.add_tab("i70")
        self.h.add_tab("worktool")
        self.ws, self.box = os.path.join(tmp, "d_ws"), os.path.join(tmp, "box")
        os.makedirs(self.box)
        open(team_layout.table_path(self.box, 7), "w").write("{}")

    def __call__(self, cmd, env=None, timeout=120, stdout_only=False):
        self.calls.append(list(cmd))
        if cmd[0] == "herdr":
            return self.h(cmd[1:])
        if cmd[:3] == ["gh", "auth", "token"]:
            return 0, "tok"
        if cmd[:3] == ["gh", "pr", "view"]:
            return 0, json.dumps({"state": self.pr_state, "headRefOid": "abc", "baseRefName": "agent",
                                  "mergeCommit": {"oid": "m" * 40} if self.pr_state == "MERGED" else None})
        if cmd[:3] == ["gh", "issue", "view"]:
            return 0, json.dumps({"state": "OPEN"})
        if cmd[0] == "git" and any(x in cmd for x in ("fetch", "merge-base", "merge")):
            return 0, ""
        if cmd[0] == "git" and "symbolic-ref" in cmd:
            return 0, "agent"
        if cmd[0] == "git":
            return FakeGit()(cmd)
        if cmd[0] == "bash":
            return 0, f"已刪除：{self.ws}/worktree/7/demo"
        return 0, ""

    def main(self, *extra):
        args = ["--issue", "7", "--repo", "o/r", "--gh-user", "adm", "--ws", self.ws, "--branch", "feat/7-demo",
                "--prune", PRUNE, "--box", self.box, "--execute", *extra]
        if "--pr" not in extra:
            args += ["--pr", "12"]
        saved = cleanup._run, cleanup._json_run, cleanup._step_run
        cleanup._run = self
        cleanup._json_run = lambda cmd, env=None, timeout=120: self(cmd)
        cleanup._step_run = lambda cmd: self(cmd)
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                rc = cleanup.main(args)
        finally:
            cleanup._run, cleanup._json_run, cleanup._step_run = saved
        return rc, out.getvalue()

    def names(self):
        return sorted(a["name"] for a in self.h.agents)

    def labels(self):
        return sorted(t["label"] for t in self.h.tabs.values())


class OpenQueueEnv(FakeEnv):
    head = "a" * 40

    def __call__(self, cmd, **kwargs):
        if cmd[:3] == ["gh", "pr", "view"]:
            return 0, json.dumps({"state": "OPEN", "headRefOid": self.head,
                                  "baseRefName": "agent", "mergeCommit": None})
        if cmd[:3] == ["gh", "issue", "view"]:
            return 0, json.dumps({"state": "CLOSED", "comments": []})
        if cmd[:3] == ["gh", "api", f"repos/o/r/compare/{self.head}...agent"]:
            if self.outcome == "unavailable":
                return 1, "HTTP 503"
            included = self.outcome == "included"
            commit = {"sha": "c" * 40, "parents": [{"sha": "b" * 40},
                                                   {"sha": self.head if included else "d" * 40}]}
            return 0, json.dumps({"status": "ahead" if included else "diverged", "ahead_by": 1,
                                  "behind_by": 0 if included else 1, "commits": [commit],
                                  "merge_base_commit": {"sha": self.head if included else "b" * 40}})
        if cmd[0] == "git":
            if "rev-parse" in cmd:
                return 0, self.head
            if "fetch" in cmd and self.outcome == "unavailable":
                return 1, "fetch failed"
            if "merge-base" in cmd and self.head in cmd and self.outcome != "included":
                return 1, ""
        return super().__call__(cmd, **kwargs)


class MainFlowTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = self._t.name

    def test_agents_phase_closes_non_lead_agents_only_and_keeps_everything_else(self):
        env = FakeEnv(self.tmp)
        res = os.path.join(self.tmp, "agents.json")
        rc, _ = env.main("--closed-unmerged", "--phase", "agents", "--agents-result", res)
        self.assertEqual(rc, 0)
        self.assertEqual(env.names(), ["i7-claude-lead"])
        self.assertEqual(env.labels(), ["i7", "i70", "worktool"])
        self.assertFalse([c for c in env.calls if c[0] == "bash"], "agents 階段不得動 worktree")
        self.assertTrue(os.path.exists(team_layout.table_path(env.box, 7)))
        self.assertTrue(os.path.exists(res))

    def test_residual_after_close_is_exit_1_and_listed(self):
        env = FakeEnv(self.tmp, fail=("pane close",))
        rc, out = env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["residual"], ["i7-codex-builder"])

    def test_rest_phase_without_pr_cleans_worktree_table_and_records_earlier_closes(self):
        env = FakeEnv(self.tmp, pr_state="NONE")
        res, cm = os.path.join(self.tmp, "agents.json"), os.path.join(self.tmp, "c.md")
        self.assertEqual(env.main("--pr", "0", "--closed-unmerged", "--phase", "agents", "--agents-result", res)[0], 0)
        rc, _ = env.main("--pr", "0", "--closed-unmerged", "--phase", "rest", "--agents-result", res, "--comment-out", cm)
        self.assertEqual(rc, 0)
        prune = [c for c in env.calls if c[0] == "bash"]
        self.assertEqual(prune[-1], ["bash", PRUNE, env.ws, "--branch", "feat/7-demo", "--closed-unmerged"])
        self.assertFalse(os.path.exists(team_layout.table_path(env.box, 7)))
        text = open(cm, encoding="utf-8").read()
        self.assertIn("i7-codex-builder", text)
        self.assertIn("位置表", text)
        self.assertFalse([c for c in env.calls if c[:3] == ["gh", "pr", "view"]], "尚無 PR 不查 PR")

    def test_merged_rest_phase_fetches_fast_forwards_then_prunes(self):
        env = FakeEnv(self.tmp, pr_state="MERGED")
        rc, _ = env.main("--phase", "rest")
        self.assertEqual(rc, 0)
        idx = lambda pred: next(i for i, c in enumerate(env.calls) if pred(c))   # noqa: E731
        fetch = idx(lambda c: c[0] == "git" and "fetch" in c)
        ff = idx(lambda c: c[0] == "git" and "--ff-only" in c)
        prune = idx(lambda c: c[0] == "bash")
        self.assertLess(fetch, ff)
        self.assertLess(ff, prune)
        self.assertEqual(env.calls[prune], ["bash", PRUNE, env.ws, "--issue", "7"])

    def test_no_pr_without_flag_is_refused_and_nothing_closed(self):
        env = FakeEnv(self.tmp, pr_state="NONE")
        rc, out = env.main("--pr", "0")
        self.assertEqual(rc, 1)
        self.assertIn("尚無 PR", json.loads(out)["reason"])
        self.assertEqual(env.names(), ["i7-claude-lead", "i7-codex-builder"])

    def test_open_pr_cleanup_requires_confirmed_head_in_target(self):
        for phase in ("agents", "rest"):
            for outcome in ("missing", "unavailable", "included"):
                with self.subTest(phase=phase, outcome=outcome):
                    env = OpenQueueEnv(os.path.join(self.tmp, phase, outcome), pr_state="OPEN")
                    env.outcome = outcome
                    rc, out = env.main("--phase", phase)
                    allowed = outcome == "included"
                    self.assertEqual(rc, 0 if allowed else 1, out)
                    expected = ["i7-claude-lead"]
                    if not allowed or phase != "agents":
                        expected.append("i7-codex-builder")
                    self.assertEqual(env.names(), expected)
                    self.assertEqual(any(c[0] == "bash" for c in env.calls), allowed and phase == "rest")

    def test_open_pr_with_flag_is_still_refused(self):
        env = FakeEnv(self.tmp, pr_state="OPEN")
        rc, _ = env.main("--closed-unmerged")
        self.assertEqual(rc, 1)
        self.assertEqual(env.names(), ["i7-claude-lead", "i7-codex-builder"])


if __name__ == "__main__":
    unittest.main()
