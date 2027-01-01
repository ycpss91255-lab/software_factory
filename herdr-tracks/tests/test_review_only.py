import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths
import init_helpers
import launch_env
from init_helpers import INDEPENDENT_ISSUE_GH, complete_marker, trust_home
import test_lead_run

USE = Path(__file__).resolve().parents[1] / "use"
FAKE_HERDR = """#!/usr/bin/env python3
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parent / "panes"
args = [a for i, a in enumerate(sys.argv[1:]) if "--workspace" not in sys.argv[i:i + 2]]
rows = [json.loads(p.read_text()) for p in sorted(root.iterdir())]
if args[:2] == ["tab", "list"]:
    result = dict(tabs=[dict(tab_id="t7", label="i7", workspace_id="w1")])
elif args[:2] == ["pane", "list"]:
    result = dict(panes=rows)
elif args[:2] == ["agent", "list"]:
    result = dict(agents=rows)
elif args[:2] == ["agent", "get"]:
    result = dict(agent=next(r for r in rows if r["name"] == args[2]))
elif args[:2] == ["pane", "close"]:
    (root / args[2]).unlink()
    result = {}
else:
    raise SystemExit(1)
print(json.dumps(dict(result=result)))
"""
FAKE_DRIVER = """
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, os.environ["USE"])
import herdr_drive
import team_layout

def value(flag):
    return sys.argv[sys.argv.index(flag) + 1]

def finish(code, **output):
    print(json.dumps(output))
    raise SystemExit(code)

root = Path(__file__).resolve().parent
role, name = value("--role"), value("--name")
call = dict(argv=sys.argv[1:], role=role, task=Path(value("--task-file")).read_text())
with (root / "driver.log").open("a") as log:
    log.write(json.dumps(call) + "\\n")
if role not in ("reviewer-spec", "reviewer-standards"):
    finish(1, status="failed", error="unexpected role")
pane = "p-" + role
(root / "panes" / pane).write_text(json.dumps(dict(
    name=name, pane_id=pane, tab_id="t7", workspace_id="w1", agent_status="idle")))
box = value("--box")
table = team_layout.load_table(box, 7)[0] or team_layout.new_table(7, "t7", value("--workspace"), None, False, 0.5)
table["slots"].update({"lead": "p-lead", role: pane})
table["column"] = [key for key in table["slots"] if key != "lead"]
team_layout.save_table(box, 7, table)

head, base = os.environ["EXPECTED_HEAD"], os.environ["EXPECTED_BASE"]
case = os.environ["SCENARIO"]
if case == "move":
    subprocess.run(["git", "-C", os.environ["REPO"], "branch", "-f", "candidate", base], check=True)
result = dict(role=role, head_sha=head, base_sha=base, status="pass", blockers=[])
if role == os.environ["BAD_ROLE"]:
    if case == "missing":
        finish(4, status="failed", error="結果檔仍不合格：結果檔不存在")
    elif case == "crashed":
        raise SystemExit("crashed")
    elif case == "failed":
        result.update(status="fail", blockers=["blocked"])
    elif case == "wrong_head":
        result.update(head_sha=base)
    elif case == "wrong_base":
        result.update(base_sha=head)
    elif case == "duplicate":
        result.update(role=({"reviewer-spec", "reviewer-standards"} - {role}).pop())
errors = herdr_drive.validate(result, json.loads(Path(value("--schema-file")).read_text()))
if errors:
    finish(4, status="failed", error="結果檔仍不合格：" + "；".join(errors))
finish(0, status="ok", result=result, cached=False)
"""


FAKE_PR_GH = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
data = json.loads((root / "pr.json").read_text())
args = sys.argv[1:]
text = " ".join(args)
if args[:2] == ["pr", "list"]:
    reply = json.dumps([data["pr"]])
elif args[:2] == ["pr", "view"]:
    reply = json.dumps(data["pr"])
elif args[:2] == ["pr", "diff"]:
    reply = data["diff"]
elif args[:2] == ["issue", "view"]:
    reply = json.dumps(data["issue"])
elif args[:2] == ["api", "graphql"] and "pullRequest(" in text:
    pull = dict(headRefOid=data["pr"]["headRefOid"])
    for key, nodes in data["rows"].items():
        pull[key] = dict(totalCount=len(nodes), nodes=nodes, pageInfo=dict(hasNextPage=False, endCursor=None))
    reply = json.dumps(dict(data=dict(repository=dict(pullRequest=pull))))
elif args[:1] == ["api"] and "/commits/" in text:
    reply = json.dumps(data["commit"])
else:
    os.execv(root / "gh-base", ["gh", *args])
with (root / "gh.log").open("a") as log:
    log.write(text + "\\n")
print(reply)
"""


class ReviewOnlyTest(unittest.TestCase):
    ENTRY = USE / "lead_run.py"

    def setUp(self):
        self.ws = Path(_paths.tmpdir()) / "demo_ws"
        self.repo = self.ws / "src"
        self.repo.mkdir(parents=True)
        complete_marker(str(self.ws))
        self.home = self.ws / "home"
        self.home.mkdir()
        trust_home(str(self.home), str(self.ws))
        self.box = self.ws / ".box"
        self.box.mkdir(exist_ok=True)
        self.config = self.ws / "config.toml"
        self.config.write_text(test_lead_run.BaseResolveTest.CFG % 'code_review="claude"\n'
                               + '[workspace]\ndefault_branch="topic"\n')
        self.git("init", "-q", "-b", "topic")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.base = self.commit("before")
        self.head = self.commit("after")
        self.git("branch", "candidate")
        self.git("init", "-q", "--bare", str(self.ws / "origin.git"))
        self.git("remote", "add", "origin", str(self.ws / "origin.git"))
        self.git("push", "-q", "origin", "topic")
        panes = self.ws / "panes"
        panes.mkdir()
        (panes / "p-lead").write_text(json.dumps(dict(
            name="i7-claude-lead", pane_id="p-lead", tab_id="t7", workspace_id="w1", agent_status="working")))
        self.driver = self.ws / "driver.py"
        self.driver.write_text(FAKE_DRIVER)
        self.gh_log = self.ws / "gh.log"
        gh = INDEPENDENT_ISSUE_GH.replace("#!/bin/sh\n", f"#!/bin/sh\necho \"$*\" >> '{self.gh_log}'\n", 1)
        for name, text in (("gh", gh), ("herdr", FAKE_HERDR)):
            exe = self.ws / name
            exe.write_text(text)
            exe.chmod(0o755)

    def prepare_normal_flow(self):
        launch_env.tools(self.ws)
        self.config.write_text(launch_env.configured(self.config.read_text(), self.ws, str(self.home)))
        self.git("remote", "set-url", "--push", "origin", "https://github.com/o/r.git")
        gh = self.ws / ("gh-base" if (self.ws / "gh-base").exists() else "gh")
        gh.write_text(gh.read_text().replace('case "$1 $2" in', '''case "$1 $2" in
"auth status"|"api -i"|"api repos/o/r/rulesets") echo '[]'; exit 0 ;;
"repo view")
    case "$*" in
        *defaultBranchRef*) echo topic; exit 0 ;;
        *) if [ "$GH_TOKEN" = fake-adm ]; then echo '{"viewerPermission":"MAINTAIN"}'
           else echo '{"viewerPermission":"WRITE"}'; fi; exit 0 ;;
    esac; exit 0 ;;
"api repos/o/r") echo '{"allow_merge_commit":true,"delete_branch_on_merge":true}'; exit 0 ;;
"api repos/o/r/rules/branches/topic")
    echo '[{"type":"pull_request"},{"type":"non_fast_forward"},{"type":"merge_queue","parameters":{"merge_method":"MERGE"}}]'; exit 0 ;;
'''))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, value):
        (self.repo / "demo").write_text(value)
        self.git("add", "demo")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def run_cli(self, *args, scenario="ok", bad_role="reviewer-standards"):
        env = dict(os.environ, HOME=str(self.home), PATH=str(self.ws) + os.pathsep + os.environ["PATH"],
                   EXPECTED_BASE=self.base, EXPECTED_HEAD=self.head, SCENARIO=scenario, BAD_ROLE=bad_role,
                   REPO=str(self.repo), USE=str(USE))
        for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            env.pop(name, None)
        return subprocess.run(
            [sys.executable, "-I", self.ENTRY, "--config", self.config, "--issue", "7", "--slug", "demo",
             "--ws", self.ws, "--cwd", self.repo, "--driver", self.driver, *args],
            cwd=self.ws, env=env, text=True, capture_output=True, timeout=40)

    def cli(self, start, target, **options):
        return self.run_cli("--review-only", target, "--review-from", start, **options)

    def normal_flow(self):
        args = ["--config", str(self.config), "--issue", "7", "--slug", "demo",
                "--ws", str(self.ws), "--cwd", str(self.repo), "--no-behavior"]
        init_helpers.dispatched(self, args, home=str(self.home))
        return self.run_cli("--no-behavior")

    def dispatched(self):
        log = self.ws / "driver.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def test_reject_invalid_review_range_before_dispatch(self):
        for start, target in ((self.base[:8], self.head), (self.base, self.head[:8]),
                              ("a" * 40, self.head), (self.base, "b" * 40),
                              (self.head, self.head), (self.head, self.base)):
            with self.subTest(start=start, target=target):
                result = self.cli(start, target)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(json.loads(result.stdout)["error"])
                self.assertEqual(self.dispatched(), [])

    def review(self, target, scenario="ok", bad_role="reviewer-standards"):
        return self.cli(self.base, target, scenario=scenario, bad_role=bad_role)

    def summary(self, result, code):
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        output = json.loads(result.stdout)
        path = Path(output["summary_file"])
        self.assertTrue(path.is_file(), output)
        summary = json.loads(path.read_text())
        self.assertEqual(summary["head_sha"], self.head)
        self.assertEqual(summary["base_sha"], self.base)
        self.assertIs(summary["review_only"], True)
        self.assertEqual([p.name for p in (self.ws / "panes").iterdir()], ["p-lead"])
        return summary

    def test_failed_dispatch_preflight_allows_review_only(self):
        normal = self.run_cli()
        self.assertNotEqual(normal.returncode, 0, normal.stdout)
        self.assertIn("預檢失敗", json.loads(normal.stdout)["error"])
        self.assertEqual(self.dispatched(), [])
        summary = self.summary(self.review(self.head), 0)
        self.assertEqual(summary["status"], "pass")
        self.assertCountEqual([c["role"] for c in self.dispatched()], ["reviewer-spec", "reviewer-standards"])

    def test_two_read_only_reviews_without_pr(self):
        summary = self.summary(self.review(self.head), 0)
        self.assertEqual(summary["status"], "pass")
        self.assertIs(summary["branch_moved"], False)
        files = summary["review_files"]
        self.assertEqual(len(set(files)), 2)
        reviews = [json.loads(Path(path).read_text()) for path in files]
        self.assertCountEqual([r["role"] for r in reviews], ["reviewer-spec", "reviewer-standards"])
        for review in reviews:
            self.assertEqual(review["head_sha"], self.head)
            self.assertEqual(review["base_sha"], self.base)
            self.assertEqual(review["status"], "pass")
            self.assertEqual(review["blockers"], [])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        calls = self.dispatched()
        self.assertCountEqual([c["role"] for c in calls], ["reviewer-spec", "reviewer-standards"])
        for call in calls:
            argv = call["argv"]
            options = dict(zip(argv, argv[1:]))
            self.assertEqual(options["--name"], "i7-claude-" + call["role"].replace("reviewer-", "review-"))
            self.assertEqual(options["--kind"], "claude")
            self.assertEqual(options["--gh-user"], "rev")
            self.assertEqual(options["--audit-role"], "reviewer")
            for guard in ("--edit-guard", "--shell-guard"):
                self.assertRegex(options[guard], r"--role reviewer(\s|$)")
            self.assertNotIn("--git-email", argv)
            self.assertIn(self.head, call["task"])
            self.assertIn(self.base, call["task"])

    def test_standards_review_flags_free_text_routing(self):
        self.summary(self.review(self.head), 0)
        task = {call["role"]: call["task"] for call in self.dispatched()}["reviewer-standards"]
        guidance = "\n".join(line for line in task.splitlines() if "自由文字" in line)
        self.assertRegex(guidance, "(不得|禁止|不可|不能).*自由文字")
        self.assertRegex(guidance, "指出|提出|回報")
        self.assertRegex(guidance, "固定欄位|固定值")
        self.assertIn("嚴格", guidance)

    def test_moving_branch_keeps_original_sha(self):
        summary = self.summary(self.review("candidate", "move"), 0)
        self.assertIs(summary["branch_moved"], True)
        self.assertEqual(self.git("rev-parse", "candidate"), self.base)
        self.assertEqual(len(summary["review_files"]), 2)
        for path in summary["review_files"]:
            self.assertEqual(json.loads(Path(path).read_text())["head_sha"], self.head)

    def test_require_two_distinct_passing_results_for_same_range(self):
        for case in ("failed", "missing", "wrong_head", "wrong_base", "duplicate"):
            with self.subTest(case=case):
                summary = self.summary(self.review(self.head, case), 1)
                self.assertNotEqual(summary["status"], "pass")
                self.assertTrue(summary["blockers"])

    def open_pr(self):
        worktree = self.ws / "worktree" / "7" / "demo"
        self.git("worktree", "add", "-q", "-b", "feat/7-demo", str(worktree), "topic")
        (worktree / "guide.md").write_text("guide\n")
        message = "docs(demo): 補充說明（#7）"
        self.git("-C", str(worktree), "add", "guide.md")
        self.git("-C", str(worktree), "commit", "-qm", message)
        self.git("push", "-q", "origin", "feat/7-demo")
        self.git("fetch", "-q", "origin")
        self.base, self.head = self.head, self.git("rev-parse", "feat/7-demo")
        handoff = dict(phase="build", role="builder", issue=7, pr=17, head_sha=self.head, status="ok",
                       decisions=[], blockers=[], next="審查", task_hash="0" * 16)
        comment = dict(author=dict(login="bld"), url="https://github.com/o/r/issues/7#issuecomment-1",
                       createdAt="2026-12-30T00:00:00Z",
                       body=f"結論：已完成 {self.head}，請審查。\n\n```json\n{json.dumps(handoff)}\n```")
        file = dict(path="guide.md", additions=1, deletions=0, changeType="ADDED")
        sections = ("事件", "Commit 對照表", "Test seams", "未涵蓋", "檢查結果")
        body = "Closes #7\n\n" + "\n\n".join(f"## {name}\n{self.head}" for name in sections)
        (self.ws / "pr.json").write_text(json.dumps(dict(
            pr=dict(number=17, state="OPEN", title=message, body=body,
                    baseRefName="topic", headRefName="feat/7-demo", headRefOid=self.head,
                    createdAt="2026-12-30T00:00:00Z", closingIssuesReferences=[dict(number=7)]),
            issue=dict(number=7, state="OPEN", title="t", body="補充說明", labels=[], comments=[comment]),
            rows=dict(commits=[dict(commit=dict(oid=self.head))], files=[file], comments=[comment], reviews=[]),
            commit=dict(sha=self.head, parents=[dict(sha=self.base)],
                        commit=dict(message=message, author=dict(email="fixture@example.test")),
                        files=[dict(filename="guide.md", status="added", additions=1, deletions=0, patch="@@ -0,0 +1 @@\n+guide")]),
            diff=self.git("diff", self.base, self.head) + "\n")))
        (self.ws / "gh").rename(self.ws / "gh-base")
        gh = self.ws / "gh"
        gh.write_text(FAKE_PR_GH)
        gh.chmod(0o755)

    def test_review_only_cannot_supply_normal_merge_evidence(self):
        self.open_pr()
        self.prepare_normal_flow()
        summary = self.summary(self.review(self.head), 0)
        self.assertEqual(summary["status"], "pass")
        reviewed = len(self.dispatched())
        result = self.normal_flow()
        self.assertIn("reviewer-spec", [c["role"] for c in self.dispatched()[reviewed:]], result.stdout + result.stderr)
        self.assertNotEqual(json.loads(result.stdout)["status"], "done")
        self.assertNotRegex(self.gh_log.read_text(), r"(?m)^pr merge\b|^api .*/pulls/17/merge\b|\bmutation\b")

    def test_review_only_keeps_branches_and_pull_requests_unchanged(self):
        refs = ("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
        remote = ("ls-remote", str(self.ws / "origin.git"))
        before = self.git(*refs), self.git(*remote)
        summary = self.summary(self.review("candidate"), 0)
        self.assertIs(summary["branch_moved"], False)
        self.assertEqual((self.git(*refs), self.git(*remote)), before)
        calls = self.gh_log.read_text() if self.gh_log.exists() else ""
        self.assertNotRegex(calls, r"(?m)^(pr|issue) (create|comment|review|edit|merge|close|reopen|ready)\b")
        self.assertNotRegex(calls, r"(?m)^api(?! graphql\b).*\s(-X|--method|-[fF]|--(raw-)?field|--input)\b")
        self.assertNotRegex(calls, r"\bmutation\b")

    def test_either_reviewer_failure_prevents_pass(self):
        for role, case in (("reviewer-spec", "failed"), ("reviewer-spec", "missing"),
                           ("reviewer-spec", "crashed"), ("reviewer-standards", "crashed")):
            with self.subTest(role=role, case=case):
                summary = self.summary(self.review(self.head, case, role), 1)
                self.assertNotEqual(summary["status"], "pass")
                self.assertTrue(summary["blockers"])

    def test_normal_flow_still_starts_from_builder_after_review_only(self):
        self.prepare_normal_flow()
        self.summary(self.review(self.head), 0)
        reviewed = len(self.dispatched())
        result = self.normal_flow()
        self.assertNotEqual(json.loads(result.stdout)["status"], "done")
        self.assertEqual([c["role"] for c in self.dispatched()[reviewed:]][:1], ["builder"])
        self.assertNotRegex(self.gh_log.read_text(), r"(?m)^pr merge\b")
