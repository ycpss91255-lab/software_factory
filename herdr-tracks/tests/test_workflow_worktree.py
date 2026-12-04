"""一個 workflow 一個 worktree（#105）：佈局 <name>_ws/src 與 <name>_ws/worktree/<issue>/<slug>（#26、#238）。"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_workflow import base_args, run, steps  # noqa: E402

WS = "<name>_ws"


def args(**kw):
    a = base_args()
    a["ws"] = WS
    a.update(kw)
    return a


def plan(a):
    rc, out, _ = run(a)
    assert rc == 0, out
    return out["result"]["plan"]


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowWorktreeTest(unittest.TestCase):
    def test_plan_lists_worktree_path_and_branch(self):
        w = plan(args())["worktree"]
        self.assertEqual(w["branch"], "feat/7-demo")
        self.assertEqual((w["issueDir"], w["slug"]), ("7", "demo"))
        self.assertEqual(w["path"], f"{WS}/worktree/7/demo")
        self.assertEqual(w["src"], f"{WS}/src")

    def test_branch_type_from_issue(self):
        a = args()
        a["issue"]["branchType"] = "fix"
        w = plan(a)["worktree"]
        self.assertEqual((w["branch"], w["path"]), ("fix/7-demo", f"{WS}/worktree/7/demo"))

    def test_worktree_dir_name_is_fixed(self):
        for bad in (".wt", ".worktree", "wt"):
            rc, out, _ = run(args(wtDir=bad))
            self.assertNotEqual(rc, 0, bad)
            self.assertIn("wtDir", out["error"], bad)
        self.assertEqual(plan(args(wtDir="worktree"))["worktree"]["path"], f"{WS}/worktree/7/demo")

    def test_supervisor_task_uses_worktree_path_for_builder(self):
        task = steps({"result": {"plan": plan(args())}})["i7-claude-supervisor"]["task"]
        self.assertIn(f"{WS}/worktree/7/demo", task)
        self.assertIn("--cwd " + f"{WS}/worktree/7/demo", task)  # builder 的 pane 在 worktree 內
        self.assertNotIn(".worktrees", task)

    def test_add_script_used_when_given(self):
        task = steps({"result": {"plan": plan(args(wtAdd="<tools>/worktree-add.sh"))}})["i7-claude-supervisor"]["task"]
        self.assertIn(f"<tools>/worktree-add.sh {WS} feat/7-demo", task)

    def test_fallback_git_commands_without_script(self):
        w = plan(args())["worktree"]
        self.assertIn("git -C " + f"{WS}/src worktree add", w["add"])
        self.assertIn("origin/main", w["add"])
        self.assertIn(f"{WS}/worktree/7/demo", w["add"])

    def test_cleanup_command_after_merge(self):
        p = plan(args(wtPrune="<tools>/worktree-prune.sh"))
        c = p["cleanup"]
        self.assertEqual(c["command"], f"<tools>/worktree-prune.sh {WS} --issue 7")   # 同 issue 整個資料夾一次清理
        self.assertIn("merge", c["when"])
        self.assertNotIn("--closed-unmerged", c["command"])  # 預設只清已併入的

    def test_cleanup_never_forces(self):
        p = plan(args())
        self.assertNotIn("--force", json.dumps(p))
        self.assertNotIn("branch -D", json.dumps(p))

    def test_no_worktree_for_research_issue(self):
        a = args()
        a["issue"].update(kind="research", task="查資料", lenses=[])
        self.assertNotIn("worktree", plan(a))

    def test_split_issue_has_no_worktree(self):
        a = args()
        a["issue"]["subIssues"] = [8, 9]
        self.assertNotIn("worktree", plan(a))

    def test_bad_slug_rejected(self):
        for bad in ("a/b", "../x", "A B", ""):
            a = args()
            a["issue"]["slug"] = bad
            rc, out, _ = run(a)
            self.assertNotEqual(rc, 0, bad)
            self.assertIn("slug", out["error"], bad)

    def test_bad_branch_type_rejected(self):
        a = args()
        a["issue"]["branchType"] = "main"
        rc, out, _ = run(a)
        self.assertNotEqual(rc, 0)
        self.assertIn("branchType", out["error"])

    def test_wtdir_must_not_escape(self):
        for bad in ("../x", "a/b", "/abs"):
            rc, out, _ = run(args(wtDir=bad))
            self.assertNotEqual(rc, 0, bad)
            self.assertIn("wtDir", out["error"], bad)

    def test_ws_defaults_to_cwd_for_backward_compat(self):
        a = base_args()
        w = plan(a)["worktree"]
        self.assertEqual(w["path"], "<workdir>/worktree/7/demo")

    def test_remote_machine_uses_given_remote_paths(self):
        """遠端同樣佈局：路徑以遠端的 ws 為準；遠端 shell 不一定是 posix，不加 WT_DIR_NAME= 前綴。"""
        a = args(ws="C:/<ws>", wtAdd="C:/<tools>/worktree-add.sh")
        a["machine"] = {"label": "M", "sshTarget": "<user>@<host>", "remoteHome": "C:/Users/<user>"}
        w = plan(a)["worktree"]
        self.assertEqual(w["path"], "C:/<ws>/worktree/7/demo")
        self.assertEqual(w["add"], "C:/<tools>/worktree-add.sh C:/<ws> feat/7-demo")
        self.assertNotIn("WT_DIR_NAME", w["add"])

    def test_local_scripts_never_get_dir_name_env(self):
        w = plan(args(wtAdd="<tools>/worktree-add.sh", wtPrune="<tools>/worktree-prune.sh"))
        self.assertNotIn("WT_DIR_NAME", json.dumps(w))


if __name__ == "__main__":
    unittest.main()
