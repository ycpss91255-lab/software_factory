import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cleanup  # noqa: E402
import handoff  # noqa: E402

PRUNE = "<tools>/worktree-prune.sh"


def agent(name, pane, tab):
    return {"name": name, "pane_id": pane, "tab_id": tab, "agent": "claude"}


def tab(tid, label, panes=1):
    return {"tab_id": tid, "label": label, "pane_count": panes}


def mkplan(**kw):
    args = dict(issue=7, pr_state="MERGED", agents=[], tabs=[], ws="<ws>", branch="feat/7-demo", prune=PRUNE)
    args.update(kw)
    return cleanup.plan(**args)


def cmds(p):
    return [i["command"] for i in p["items"]]


class OwnershipTest(unittest.TestCase):
    def test_owned_agent(self):
        self.assertTrue(cleanup.owned_agent(7, "i7-claude-supervisor"))
        self.assertTrue(cleanup.owned_agent(7, "i7-codex-review-logic"))
        self.assertFalse(cleanup.owned_agent(7, "i70-claude-supervisor"))
        self.assertFalse(cleanup.owned_agent(7, "i7-claude"))
        self.assertFalse(cleanup.owned_agent(7, "ctest-claude"))
        self.assertFalse(cleanup.owned_agent(7, None))

    def test_owned_tab(self):
        self.assertTrue(cleanup.owned_tab(7, "󰄛 i7"))
        self.assertTrue(cleanup.owned_tab(7, "i7"))
        self.assertFalse(cleanup.owned_tab(7, "i70"))
        self.assertFalse(cleanup.owned_tab(7, "worktool"))


class PlanTest(unittest.TestCase):
    def test_refuses_when_pr_not_merged(self):
        p = mkplan(pr_state="OPEN", agents=[agent("i7-claude-sup", "w1:p2", "w1:t7")])
        self.assertFalse(p["allowed"])
        self.assertEqual(p["items"], [])
        self.assertIn("尚未合併", p["reason"])

    def test_closes_owned_tab_and_worktree(self):
        p = mkplan(agents=[agent("i7-claude-sup", "w1:p2", "w1:t7"), agent("i7-codex-builder", "w1:p3", "w1:t7")],
                   tabs=[tab("w1:t7", "󰄛 i7", 2), tab("w1:t1", "worktool")])
        self.assertTrue(p["allowed"])
        self.assertIn(["herdr", "tab", "close", "w1:t7"], cmds(p))
        self.assertNotIn(["herdr", "tab", "close", "w1:t1"], cmds(p))
        self.assertIn(["bash", PRUNE, "<ws>", "--issue", "7"], cmds(p))   # 同 issue 整個資料夾一次清理（#238）

    def test_other_issues_and_user_agents_untouched(self):
        p = mkplan(agents=[agent("i70-claude-sup", "w1:p5", "w1:t70"), agent("my-claude", "w1:p6", "w1:t1")],
                   tabs=[tab("w1:t70", "i70"), tab("w1:t1", "worktool")])
        flat = json.dumps(cmds(p))
        for x in ("w1:p5", "w1:p6", "w1:t70", "w1:t1"):
            self.assertNotIn(x, flat)

    def test_foreign_agent_in_owned_tab_keeps_tab(self):
        p = mkplan(agents=[agent("i7-claude-sup", "w1:p2", "w1:t7"), agent("my-claude", "w1:p9", "w1:t7")],
                   tabs=[tab("w1:t7", "i7", 2)])
        self.assertNotIn(["herdr", "tab", "close", "w1:t7"], cmds(p))
        self.assertIn(["herdr", "pane", "close", "w1:p2"], cmds(p))
        self.assertNotIn(["herdr", "pane", "close", "w1:p9"], cmds(p))
        self.assertTrue(any("w1:t7" in s["what"] and "非本 issue" in s["reason"] for s in p["skipped"]))

    def test_owned_agent_outside_tab_closes_pane(self):
        p = mkplan(agents=[agent("i7-agy-research", "w1:p4", "w1:t3")], tabs=[tab("w1:t3", "other")])
        self.assertIn(["herdr", "pane", "close", "w1:p4"], cmds(p))

    def test_machine_prefix_and_remote_box(self):
        p = mkplan(agents=[agent("i7-claude-sup", "w1:p2", "w1:t7")], tabs=[tab("w1:t7", "i7")],
                   machine="Win", ssh_target="<user>@<host>", ssh_key="<key>", remote_box="work\\.box")
        self.assertIn(["herdr", "--machine", "Win", "tab", "close", "w1:t7"], cmds(p))
        remote = [c for c in cmds(p) if c[0] == "ssh"]
        self.assertEqual(len(remote), 1)
        self.assertIn("i7-*", remote[0][-1])
        self.assertNotIn("i70", remote[0][-1])
        self.assertEqual(remote[0][-2], "<user>@<host>")

    def test_remote_worktree_removed_with_rmdir(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", ssh_key="<key>", remote_box="work\\.box",
                   remote_worktree="work\\proj_ws\\.worktree\\feat-7-demo")
        item = [i for i in p["items"] if i["kind"] == "remote_worktree"]
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0]["command"][0], "ssh")
        self.assertIn("rmdir /s /q", item[0]["command"][-1])
        self.assertIn("feat-7-demo", item[0]["command"][-1])

    def test_non_standard_branch_falls_back_to_branch_option(self):
        p = mkplan(branch="chore/herdr-templates")
        self.assertIn(["bash", PRUNE, "<ws>", "--branch", "chore/herdr-templates"], cmds(p))

    def test_remote_worktree_new_layout_removed_then_empty_issue_dir_dropped_best_effort(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", remote_box="work\\.box",
                   remote_worktree="work\\proj_ws\\worktree\\7\\demo")
        kinds = [i["kind"] for i in p["items"]]
        item = p["items"][kinds.index("remote_worktree")]
        self.assertEqual(item["command"][-1], 'rmdir /s /q "work\\proj_ws\\worktree\\7\\demo"')   # 主指令只管 slug，成敗由驗證決定
        self.assertIn('work\\proj_ws\\worktree\\7\\demo', item["verify"][-1])
        issue_dir = p["items"][kinds.index("remote_issue_dir")]
        self.assertEqual(kinds.index("remote_issue_dir"), kinds.index("remote_worktree") + 1)
        self.assertEqual(issue_dir["command"][-1], 'rmdir "work\\proj_ws\\worktree\\7" 2>nul')       # 非遞迴：非空會失敗而保留
        self.assertTrue(issue_dir.get("best_effort"))

    def test_remote_issue_dir_still_holding_other_trees_is_not_a_failure(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", remote_box="work\\.box",
                   remote_worktree="work\\proj_ws\\worktree\\7\\demo")

        def run(cmd):
            if cmd[0] == "ssh" and "2>nul" in cmd[-1]:
                return 1, "目錄不是空的"       # 同 issue 還有別的 worktree
            return 0, ""
        res = cleanup.execute(p, run, dry_run=False)
        by = {r["kind"]: r["status"] for r in res["results"] if r["kind"].startswith("remote_")}
        self.assertEqual(by["remote_worktree"], "done")
        self.assertEqual(by["remote_issue_dir"], "done")

    def test_legacy_remote_worktree_has_no_issue_dir_item(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", remote_box="work\\.box",
                   remote_worktree="work\\proj_ws\\.worktree\\feat-7-demo")
        self.assertFalse([i for i in p["items"] if i["kind"] == "remote_issue_dir"])

    def test_remote_worktree_one_level_under_worktree_is_refused(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", remote_box="work\\.box", remote_worktree="work\\proj_ws\\worktree\\7")
        self.assertFalse([i for i in p["items"] if i["kind"] == "remote_worktree"])
        self.assertTrue(any("worktree" in s["reason"] and "<issue>" in s["reason"] for s in p["skipped"]))

    def test_remote_worktree_must_be_under_worktree_dir(self):
        p = mkplan(machine="Win", ssh_target="<user>@<host>", remote_box="work\\.box",
                   remote_worktree="work\\proj_ws\\src")
        self.assertFalse([i for i in p["items"] if i["kind"] == "remote_worktree"])
        self.assertTrue(any("不在 worktree\\<issue>\\<slug>" in s["reason"] for s in p["skipped"]))

    def test_no_remote_worktree_without_machine(self):
        p = mkplan(remote_worktree="work\\proj_ws\\.worktree\\feat-7-demo")
        self.assertFalse([i for i in p["items"] if i["kind"] == "remote_worktree"])

    def test_no_remote_items_without_machine(self):
        p = mkplan(remote_box="work\\.box")
        self.assertFalse([c for c in cmds(p) if c[0] == "ssh"])

    def test_local_files_only_when_issue_closed(self):
        files = ["i7-claude-sup.state.json", "i7-claude-sup.task.md", "i70-claude-sup.state.json", "notes.txt"]
        p = mkplan(box="<box>", box_files=files, issue_closed=False)
        self.assertFalse([i for i in p["items"] if i["kind"] == "local_files"])
        self.assertTrue(any("尚未關閉" in s["reason"] for s in p["skipped"]))
        p = mkplan(box="<box>", box_files=files, issue_closed=True)
        item = [i for i in p["items"] if i["kind"] == "local_files"][0]
        self.assertEqual(sorted(item["paths"]), ["<box>/i7-claude-sup.state.json", "<box>/i7-claude-sup.task.md"])


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def run_ok(self, cmd):
        self.calls.append(cmd)
        return 0, "ok"

    def test_dry_run_runs_nothing_but_worktree_preview(self):
        p = mkplan(agents=[agent("i7-claude-sup", "w1:p2", "w1:t7")], tabs=[tab("w1:t7", "i7")])
        r = cleanup.execute(p, self.run_ok, dry_run=True)
        self.assertEqual(self.calls, [["bash", PRUNE, "<ws>", "--issue", "7", "--dry-run"]])
        self.assertTrue(all(x["status"] in ("dry-run", "preview") for x in r["results"]))

    def test_execute_continues_after_failure(self):
        p = mkplan(agents=[agent("i7-claude-sup", "w1:p2", "w1:t3"), agent("i7-codex-b", "w1:p3", "w1:t3")],
                   tabs=[tab("w1:t3", "other", 2)])

        def run(cmd):
            self.calls.append(cmd)
            return (1, "boom") if cmd[-1] == "w1:p2" else (0, "ok")
        r = cleanup.execute(p, run, dry_run=False)
        self.assertIn(["herdr", "pane", "close", "w1:p3"], self.calls)   # 前一項失敗不中止
        statuses = {x["id"]: x["status"] for x in r["results"] if x["kind"] == "pane"}
        self.assertEqual(statuses, {"w1:p2": "failed", "w1:p3": "done"})

    def test_removes_local_files_via_injected_remover(self):
        removed = []
        p = mkplan(box="<box>", box_files=["i7-a-b.state.json"], issue_closed=True)
        cleanup.execute(p, self.run_ok, dry_run=False, remove=removed.append)
        self.assertEqual(removed, ["<box>/i7-a-b.state.json"])


class CommentTest(unittest.TestCase):
    def result(self, status="done"):
        return {"results": [
            {"kind": "worktree", "id": "feat/7-demo", "name": "<ws>/.worktree/feat-7-demo", "status": status,
             "output": "已刪除：<ws>/.worktree/feat-7-demo（分支 feat/7-demo）"},
            {"kind": "tab", "id": "w1:t7", "name": "i7", "status": "done", "output": ""},
            {"kind": "pane", "id": "w1:p2", "name": "i7-claude-sup", "status": "done", "output": ""},
        ], "skipped": [{"what": "tab w1:t8（i8）", "reason": "屬於其他 issue"}]}

    def test_comment_lists_everything_and_is_valid_handoff(self):
        body = cleanup.render_comment(7, 12, "abc1234", self.result(), "<ws>")
        for needle in ("worktree", "feat/7-demo", "i7-claude-sup", "w1:t7", "未清理", "屬於其他 issue"):
            self.assertIn(needle, body)
        self.assertEqual(handoff.check_comment(body), [])
        block = handoff.parse(body)
        self.assertEqual((block["phase"], block["role"], block["status"]), ("cleanup", "admin", "ok"))

    def test_failure_makes_status_failed(self):
        body = cleanup.render_comment(7, 12, "abc1234", self.result(status="failed"), "<ws>")
        self.assertEqual(handoff.parse(body)["status"], "failed")

    def test_paths_are_relative_to_ws(self):
        res = self.result()
        res["results"][0]["name"] = "/work/proj_ws/.worktree/feat-7-demo"
        res["results"][0]["output"] = "已刪除：/work/proj_ws/.worktree/feat-7-demo"
        body = cleanup.render_comment(7, 12, "abc1234", res, "/work/proj_ws")
        self.assertNotIn("/work/proj_ws", body)
        self.assertIn(".worktree/feat-7-demo", body)


class CollectTest(unittest.TestCase):
    def test_collect_parses_herdr_json(self):
        outs = {
            ("agent", "list"): {"result": {"agents": [{"name": "i7-claude-sup", "pane_id": "w1:p2", "tab_id": "w1:t7"}]}},
            ("tab", "list"): {"result": {"tabs": [{"tab_id": "w1:t7", "label": "i7", "pane_count": 1}]}},
        }

        def run(cmd):
            key = tuple(cmd[1:3])
            return 0, json.dumps(outs[key])
        agents, tabs = cleanup.collect(run)
        self.assertEqual(agents[0]["name"], "i7-claude-sup")
        self.assertEqual(tabs[0]["label"], "i7")

    def test_collect_machine_prefix(self):
        seen = []

        def run(cmd):
            seen.append(cmd)
            return 0, json.dumps({"result": {"agents": [], "tabs": []}})
        cleanup.collect(run, machine="Win")
        self.assertTrue(all(c[:3] == ["herdr", "--machine", "Win"] for c in seen))


if __name__ == "__main__":
    unittest.main()
