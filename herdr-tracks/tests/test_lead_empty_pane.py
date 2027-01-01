import inspect
import json
import os
import pickle
import subprocess
import sys
from pathlib import Path

from fake_herdr import FakeHerdr
from init_helpers import WsCase, complete_marker
from test_resources import probe_out
from test_use_check_coordinator import CFG
from test_ws_code_names import configure_code
import round_restart
import team_layout
import launch_env


def command():
    root = Path(sys.argv[0]).parent
    args = sys.argv[1:]
    key = " ".join(args[:2])
    if Path(sys.argv[0]).name == "gh":
        pr = json.loads((root / "pr").read_text())
        if key == "auth token":
            print(args[args.index("--user") + 1])
        elif key == "repo view":
            if "defaultBranchRef" in args:
                print("main")
            else:
                print(json.dumps(dict(viewerPermission="MAINTAIN" if os.environ["GH_TOKEN"] == "adm" else "WRITE")))
        elif key == "api repos/o/r":
            print('{"allow_merge_commit":true}')
        elif key == "api repos/o/r/rules/branches/main":
            print('[{"type":"pull_request"},{"type":"non_fast_forward"},{"type":"merge_queue","parameters":{"merge_method":"MERGE"}}]')
        elif key == "api repos/o/r/rulesets":
            print("[]")
        elif key == "api user":
            print(os.environ["GH_TOKEN"])
        elif key == "issue view":
            print(json.dumps(dict(body="文件", labels=[], comments=[])))
        elif key == "issue comment":
            with (root / "comments").open("a") as output:
                output.write(sys.stdin.read())
            print("https://github.com/o/r/issues/7#issuecomment-1")
        elif key == "pr list":
            print(json.dumps([pr]))
        elif key == "pr view":
            print(json.dumps(pr))
        elif key == "api graphql":
            from _snapshot_gh import snapshot_reply
            print(snapshot_reply(args, dict(pr, commits=[dict(oid=pr["headRefOid"])])))
        elif key == "api repos/o/r/commits/" + pr["headRefOid"]:
            print(json.dumps(dict(commit=dict(message="docs(x): 文件（#7）"), files=[])))
        elif key == "pr diff":
            print("")
        else:
            print("{}")
        return
    path = root / "layout"
    h = pickle.loads(path.read_bytes())
    rc, out = h(args)
    if key == "pane list":
        rows = json.loads(out)["result"]["panes"]
        for row in rows:
            row.update(workspace_id="w1", label=h.labels.get(row["pane_id"]))
        out = json.dumps({"result": {"panes": rows}})
    if key == "pane rename":
        h.labels[args[2]] = args[3]
        rc, out = 0, '{"result":{"type":"ok"}}'
    if key == "pane process-info":
        refused = h.calls[-2][:2] == ["agent", "start"]
        pid, name = (2, "sleep") if refused else (1, "fish")
        rc, out = 0, json.dumps({"result": {"process_info": {
            "shell_pid": 1, "foreground_process_group_id": pid,
            "foreground_processes": [{"pid": pid, "name": name}]}}})
    if key == "agent start":
        pane = args[args.index("--pane") + 1]
        h.starts.append((args[2], pane, h.labels.get(pane)))
        if (root / "busy").exists():
            rc, out = 1, '{"error":{"code":"agent_pane_busy"}}'
        else:
            h.add_agent(args[2], pane)
            h.agents[-1].update(workspace_id="w1", agent_status="working")
            rc, out = 0, '{"result":{"type":"ok"}}'
    if key == "agent get":
        for agent in h.agents:
            if agent["name"] == args[2]:
                rc, out = 0, json.dumps({"result": {"agent": agent}})
    if key == "agent prompt":
        rc, out = 1, '{"error":{"code":"agent_blocked"}}'
    if key == "agent read":
        rc, out = 0, (" Select login method:\n\n"
                      " ❯ 1. Claude account with subscription · Individual, Team, or Enterprise\n"
                      "   2. Anthropic Console account · API usage billing\n"
                      "   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI")
    path.write_bytes(pickle.dumps(h))
    print(out)
    sys.exit(rc)


class LeadEmptyPane(WsCase):
    def setUp(self):
        super().setUp()
        root = Path(self.tmp)
        self.layout = root / "layout"
        self.busy = root / "busy"
        self.env = dict(PATH=self.tmp + os.pathsep + os.environ["PATH"], HOME=self.home,
                        HERDR_WORKSPACE_ID="w1", HERDR_PANE_ID="p1")
        for name in ("herdr", "gh"):
            exe = root / name
            exe.write_text(f"#!{sys.executable}\nimport json, os, pickle, sys\nfrom pathlib import Path\n"
                           f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
                           + inspect.getsource(command) + "\ncommand()\n")
            exe.chmod(0o755)
        shell = root / "sh"
        shell.write_text(f"#!/bin/sh\n[ \"$*\" = -s ] || exec /bin/sh \"$@\"\ncat <<'EOF'\n{probe_out()}\nEOF\n")
        shell.chmod(0o755)
        src = Path(self.ws, "src")
        src.mkdir()
        wt = Path(self.ws, "worktree", "7", "demo")

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=src, env=self.env, text=True).strip()

        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "https://github.com/o/r.git")
        git("config", "user.name", "test")
        git("config", "user.email", "test@example.invalid")
        git("commit", "--allow-empty", "-qm", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("worktree", "add", "-q", "-b", "feat/7-demo", str(wt))
        head = git("rev-parse", "HEAD")
        body = "Closes #7\n## 事件\n文件\n## Commit 對照表\n文件\n## Test seams\n無\n## 未涵蓋\n無\n## 檢查結果\n通過"
        (root / "pr").write_text(json.dumps(dict(number=9, state="OPEN", baseRefName="main", headRefOid=head,
                                                headRefName="feat/7-demo", body=body, title="文件", files=[])))
        complete_marker(self.ws, home=self.home)
        config = root / "config.toml"
        launch_env.tools(root)
        config.write_text(launch_env.configured(CFG, self.ws, self.home))
        entry = Path(__file__).resolve().parents[1] / "use" / "lead_run.py"
        self.argv = [sys.executable, "-I", str(entry), "--config", str(config), "--issue", "7", "--slug", "demo", "--ws", self.ws,
                     "--cwd", str(src), "--base", "main", "--no-behavior"]
        box = str(Path(self.ws, ".box"))
        round_restart.update_state(box, 7, rounds={"2": dict(pr=9, head=head, restarted=True)})
        h = FakeHerdr()
        for role in ("lead", "reviewer-spec", "reviewer-standards", "tester"):
            team_layout.ensure_slot("i7", role, box, workspace="w1", run=h)
        configure_code(self.ws, "sf")
        self.name = "sf-i7-review-spec-r2"
        slots = team_layout.load_table(box, 7)[0]["slots"]
        self.pane = slots["reviewer-spec"]
        h.labels = {self.pane: self.name}
        h.starts = []
        h.calls.clear()
        self.original = set(h.rects("t1")[0])
        self.layout.write_bytes(pickle.dumps(h))

    def launch(self):
        offset = len(pickle.loads(self.layout.read_bytes()).calls)
        comments = Path(self.tmp, "comments")
        comments.write_text("")
        p = subprocess.run(self.argv, env=self.env, capture_output=True, text=True, timeout=45)
        self.report = p.stdout + p.stderr + comments.read_text()
        h = pickle.loads(self.layout.read_bytes())
        self.assertNotIn("名稱衝突", self.report)
        self.assertTrue(any(c[:3] == ["agent", "start", self.name] for c in h.calls[offset:]), self.report)
        return h

    def assert_started(self, h):
        panes = [a["pane_id"] for a in h.agents if a["name"] == self.name]
        self.assertEqual(len(panes), 1, self.report)
        self.assertEqual(sum(len(h.rects(t)[0]) for t in h.tabs), len(self.original))
        self.assertEqual(set(h.rects("t1")[0]), (self.original - {self.pane}) | {panes[0]})
        self.assertIn((self.name, panes[0], self.name), h.starts)
        self.assertEqual(h.labels[panes[0]], self.name)
        return panes[0]

    def test_takeover(self):
        h = self.launch()
        self.assertEqual(self.assert_started(h), self.pane)
        self.assertFalse(h.split_calls())

    def test_retry_after_busy(self):
        self.busy.touch()
        failed = self.launch()
        self.assertIn("agent_pane_busy", self.report)
        self.assertIn((self.name, self.pane, self.name), failed.starts)
        self.assertIn(self.pane, failed.rects("t1")[0])
        self.assertEqual(failed.labels[self.pane], self.name)
        self.assertFalse(any(a["pane_id"] == self.pane for a in failed.agents))
        self.busy.unlink()
        retried = self.launch()
        if self.assert_started(retried) != self.pane:
            self.assertNotIn(self.pane, retried.rects("t1")[0])
