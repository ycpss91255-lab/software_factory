import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401

HOOK_DIR = os.path.join(os.path.dirname(__file__), "..", "hooks")
sys.path.insert(0, os.path.abspath(HOOK_DIR))
import coordinator_stop  # noqa: E402
import ws_harness  # noqa: E402

HOOK = os.path.abspath(os.path.join(HOOK_DIR, "coordinator_stop.py"))
DOC = os.path.join(os.path.dirname(__file__), "..", "..", "skills", "tdd-workflow", "references", "hooks.md")


def plan_with(ready, deferred=()):
    return lambda state: {"ready": list(ready), "deferred": list(deferred), "capacity": {"recommended_parallel": 4}}


class StopGhTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        self.calls = self.root / "calls"
        self.calls.touch()
        gh = self.root / "gh"
        gh.write_text("""#!/bin/sh
echo "$1 $2" >> "$CALLS"
case "$1 $2" in
    "auth token") echo dummy ;;
    "api user") echo lead ;;
    "api graphql") echo '{"data":{"repository":{"issue":{"state":"CLOSED"}}}}' ;;
    *) exit 1 ;;
esac
""")
        gh.chmod(0o700)
        self.cfg = self.root / "sf.toml"
        self.cfg.write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n'
                            '[coordinator]\nname="sf-coordinator"\n')
        (self.root / "state.json").write_text("{}")
        self.queue(771)

    def queue(self, number):
        data = {"options": {"config": str(self.cfg)},
                "issues": {str(number): {"status": "queued", "slug": "demo"}}}
        (self.root / "state.queue.json").write_text(json.dumps(data))

    def stop(self, name):
        event = {"hook_event_name": "Stop", "session_name": name, "stop_hook_active": False}
        env = dict(os.environ, PATH=str(self.root), CALLS=str(self.calls))
        p = subprocess.run([sys.executable, "-I", HOOK, "--state", str(self.root / "state.json")],
                           input=json.dumps(event), capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        return self.calls.read_text().splitlines()

    def test_non_coordinator_skips_gh(self):
        for name in ("sf-i771-lead", "another-lead", "sf-i771-reviewer"):
            with self.subTest(name=name):
                self.calls.write_text("")
                self.assertEqual(self.stop(name), [])

    def test_coordinator_reuses_plan_until_queue_changes(self):
        first = self.stop("sf-coordinator")
        self.assertIn("api graphql", first)
        second = self.stop("sf-coordinator")
        self.queue(772)
        changed = self.stop("sf-coordinator")
        self.assertIn("api graphql", changed[len(second):])
        self.assertEqual(second[len(first):], [])


class StopHookTest(unittest.TestCase):
    def test_claude_stop_uses_dispatch_state(self):
        ws = "/work space/demo_ws"
        hooks = ws_harness.claude_settings(ws)["hooks"]
        self.assertIn("Stop", hooks)
        commands = [shlex.split(h["command"]) for group in hooks["Stop"]
                    for h in group["hooks"] if h["type"] == "command"]
        script = os.path.join(ws, ".herdr-tracks", "app", "hooks", "coordinator_stop.py")
        self.assertIn(["python3", "-I", script, "--state", os.path.join(ws, ".box", "coord", "state.json")],
                      commands)

    def decide(self, ready, stdin='{"hook_event_name":"Stop"}', state="/s/state.json"):
        return coordinator_stop.decide(stdin, ["--state", state], plan=plan_with(ready))

    def test_only_coordinator_blocks_for_ready_issue(self):
        def event(name):
            return json.dumps({"hook_event_name": "Stop", "session_name": name, "stop_hook_active": False})

        code, out, _ = self.decide([771], stdin=event("sf-coordinator"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["decision"], "block")
        for name in ("sf-i771-lead", "another-lead", "sf-i771-reviewer"):
            with self.subTest(name=name):
                code, out, _ = self.decide([771], stdin=event(name))
                self.assertEqual((code, out), (0, ""))

    def test_blocks_while_expand_would_dispatch(self):
        code, out, _ = self.decide([3, 5])
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual(d["decision"], "block")
        self.assertIn("expand", d["reason"])
        self.assertIn("#3", d["reason"])
        self.assertIn("/s/state.json", d["reason"])

    def test_allows_when_nothing_ready(self):
        code, out, _ = self.decide([])
        self.assertEqual((code, out), (0, ""))

    def test_stop_hook_active_lets_the_stop_through(self):
        code, out, err = self.decide([3], stdin='{"hook_event_name":"Stop","stop_hook_active":true}')
        self.assertEqual((code, out), (0, ""))
        self.assertIn("stop_hook_active", err)

    def test_bypass_stop_hook_active_false_or_string_still_blocks(self):
        for stdin in ('{"stop_hook_active":false}', '{"stop_hook_active":"true"}', '{"stop_hook_active":1}'):
            code, out, _ = self.decide([3], stdin=stdin)
            self.assertEqual(json.loads(out)["decision"], "block", stdin)

    def test_bypass_malformed_stdin_still_evaluated(self):
        code, out, _ = self.decide([3], stdin="不是 JSON")
        self.assertEqual(json.loads(out)["decision"], "block")

    def test_plan_error_allows_with_warning(self):
        def boom(state):
            raise RuntimeError("gh 失敗")
        code, out, err = coordinator_stop.decide("{}", ["--state", "/s/x.json"], plan=boom)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("expand", err)

    def test_missing_state_argument_allows(self):
        code, out, err = coordinator_stop.decide("{}", [], plan=plan_with([1]))
        self.assertEqual((code, out), (0, ""))
        self.assertIn("--state", err)

    def test_real_script_without_queue_allows(self):
        tmp = _paths.tmpdir()
        p = subprocess.run([sys.executable, "-I", HOOK, "--state", os.path.join(tmp, "s.json")], input="{}",
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_doc_describes_install_and_rule(self):
        with open(DOC, encoding="utf-8") as f:
            text = f.read()
        for needle in ("coordinator_stop.py", '"Stop"', "expand", "--state", "stop_hook_active"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
