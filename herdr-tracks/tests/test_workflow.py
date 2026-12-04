import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import roles  # noqa: E402

SCRIPT = os.path.join(HERE, "..", "workflow", "codex-herdr-tracks.js")
HARNESS = os.path.join(HERE, "workflow_harness.js")
ACCTS = {"admin": "adm", "supervisor": "sup", "lead": "led", "builder": "bld"}


def run(args, check=False):
    p = subprocess.run(["node", HARNESS, SCRIPT, "--check" if check else json.dumps(args)],
                       capture_output=True, text=True)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else {}), p.stderr


def base_args(accounts=None, **issue):
    cfg = {"forge": {"accounts": accounts or ACCTS}}
    iss = {"number": 7, "slug": "demo", "kind": "implement", "goal": "做 demo",
           "tdd": "- 行為 A", "lenses": [{"key": "logic", "prompt": "檢查邏輯"}],
           "seams": [{"interface": "demo.run(x)", "catches": "輸入輸出對應", "misses": "效能"}]}
    iss.update(issue)
    return {"dryRun": True, "repo": "<org>/<repo>", "base": "main", "workspace": "w1",
            "cwd": "<workdir>", "box": "<workdir>/.cache/agents", "driver": "<tools>/herdr_drive.py",
            "issue": iss, "resolved": roles.resolve_all(cfg)}


def steps(out):
    return {s["name"]: s for s in out["result"]["plan"]["steps"]}


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowTest(unittest.TestCase):
    def test_syntax(self):
        rc, _, err = run(None, check=True)
        self.assertEqual(rc, 0, err)

    def test_small_issue_single_track_plan(self):
        rc, out, _ = run(base_args())
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["result"]["mode"], "single")
        self.assertEqual(out["agentCalls"], 0)
        s = steps(out)
        self.assertEqual(set(s), {"i7-claude-supervisor", "i7-claude-review-logic", "i7-claude-review-standards"})
        self.assertEqual(s["i7-claude-supervisor"]["kind"], "claude")
        self.assertEqual(s["i7-claude-supervisor"]["ghUser"], "sup")
        self.assertEqual(s["i7-claude-review-logic"]["ghUser"], "sup")  # reviewer 回退 supervisor
        self.assertEqual({v["tab"] for v in s.values()}, {"i7"})

    def test_prompts_have_no_fork_and_push_to_origin(self):
        # #112：builder 對主 repo 有 write（#53），直接推 feature branch 到 origin，不使用 fork
        _, out, _ = run(base_args())
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("fork", text.lower())
        task = steps(out)["i7-claude-supervisor"]["task"]
        self.assertIn("push origin", task)

    def test_builder_kind_follows_roles(self):
        a = base_args()
        a["resolved"] = roles.resolve_all({"roles": {"coding": "agy"}, "forge": {"accounts": ACCTS}})
        _, out, _ = run(a)
        task = steps(out)["i7-claude-supervisor"]["task"]
        self.assertIn("i7-agy-builder", task)
        self.assertIn("--kind agy", task)

    def test_tester_step_only_when_account_set(self):
        _, out, _ = run(base_args())
        self.assertNotIn("i7-claude-tester", steps(out))
        _, out, _ = run(base_args(accounts=dict(ACCTS, tester="tst")))
        t = steps(out)["i7-claude-tester"]
        self.assertEqual(t["ghUser"], "tst")
        self.assertNotEqual(t["ghUser"], "bld")

    def test_reviewer_account_separate_from_builder(self):
        _, out, _ = run(base_args(accounts=dict(ACCTS, reviewer="rev")))
        self.assertEqual(steps(out)["i7-claude-review-logic"]["ghUser"], "rev")

    def test_large_issue_is_split_not_run(self):
        rc, out, _ = run(base_args(subIssues=[8, 9]))
        self.assertEqual(rc, 0)
        r = out["result"]
        self.assertEqual(r["mode"], "split")
        self.assertEqual(r["plan"]["steps"], [])
        self.assertEqual(r["subIssues"], [8, 9])
        self.assertEqual(out["agentCalls"], 0)

    def test_research_issue_has_no_build_or_review(self):
        _, out, _ = run(base_args(kind="research", task="查資料", lenses=[]))
        self.assertEqual(set(steps(out)), {"i7-claude-research"})

    def test_separation_violation_refuses_even_in_dry_run(self):
        rc, out, _ = run(base_args(accounts={"admin": "a", "supervisor": "x", "builder": "x"}))
        self.assertNotEqual(rc, 0)
        self.assertIn("相對角色", out["error"])

    def test_missing_resolved_is_error(self):
        a = base_args()
        del a["resolved"]
        rc, out, _ = run(a)
        self.assertNotEqual(rc, 0)
        self.assertIn("resolved", out["error"])

    def test_drive_command_has_kind_and_account(self):
        _, out, _ = run(base_args())
        cmd = steps(out)["i7-claude-supervisor"]["command"]
        self.assertIn("--gh-user sup", cmd)
        self.assertIn("--kind claude", cmd)
        self.assertIn("--tab i7", cmd)

    def test_machine_flags_when_configured(self):
        a = base_args()
        a["machine"] = {"label": "M", "sshTarget": "<user>@<host>", "sshKey": "<key>", "remoteHome": "C:/Users/<user>", "remoteBox": "<wd>/.box"}
        _, out, _ = run(a)
        cmd = steps(out)["i7-claude-supervisor"]["command"]
        self.assertIn("--machine M", cmd)
        self.assertIn("--remote-home C:/Users/<user>", cmd)


    def test_merge_policy_in_every_task(self):
        """合併只准 merge commit、禁直接改 base、一律 issue/PR（#96）。"""
        _, out, _ = run(base_args())
        for name, st in steps(out).items():
            task = st["task"]
            self.assertIn("gh pr merge --merge", task, name)
            self.assertIn("不 squash、不 rebase", task, name)
            self.assertIn("不直接 push 到 main", task, name)
            for bad in ("--squash", "--rebase", "--admin"):
                self.assertNotIn(bad + " ", task.replace("gh pr merge --merge", ""), name)

    def test_merge_policy_follows_base_branch(self):
        a = base_args()
        a["base"] = "release"
        _, out, _ = run(a)
        self.assertIn("不直接 push 到 release", steps(out)["i7-claude-supervisor"]["task"])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowHandoffTest(unittest.TestCase):
    def test_tasks_require_handoff_comment(self):
        rc, out, _ = run(base_args())
        self.assertEqual(rc, 0, out)
        for name, s in steps(out).items():
            self.assertIn("交接留言", s["task"], name)
            self.assertIn("task_hash", s["task"], name)
            self.assertIn("references/handoff.md", s["task"], name)

    def test_handoff_rule_forbids_agent_names(self):
        rc, out, _ = run(base_args())
        task = steps(out)["i7-claude-supervisor"]["task"]
        self.assertIn("不寫 agent 名稱", task)


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowDecisionTest(unittest.TestCase):
    def test_tasks_require_recording_decisions(self):
        rc, out, _ = run(base_args())
        self.assertEqual(rc, 0, out)
        for name, s in steps(out).items():
            self.assertIn("只在 pane 或對話裡做的決定視為沒發生", s["task"], name)
            self.assertIn("references/decisions.md", s["task"], name)

    def test_plan_has_decision_audit(self):
        rc, out, _ = run(base_args())
        audit = out["result"]["plan"]["audit"]
        self.assertIn("decisions.py audit", audit["command"])
        self.assertIn("--comments-file", audit["command"])


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowCleanupTest(unittest.TestCase):
    def test_cleanup_step_in_plan(self):
        rc, out, _ = run(base_args())
        self.assertEqual(rc, 0, out)
        c = out["result"]["plan"]["cleanup"]
        self.assertIn("cleanup.py", c["run"])
        self.assertIn("--issue 7", c["run"])
        self.assertIn("--execute", c["execute"])
        self.assertNotIn("--execute", c["run"])        # 預設只 dry-run
        self.assertIn("references/cleanup.md", c["when"])
