import json
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401,E402
import herdr_drive as hd  # noqa: E402
import test_lead_run  # noqa: E402

MARKERS = 'project_root_markers=[".herdr-tracks"]'
WS_HOOK = "python3 -I /x_ws/.herdr-tracks/app/hooks/gh_explicit_account.py"


def ws_settings(ws, data):
    os.makedirs(os.path.join(ws, ".claude"), exist_ok=True)
    with open(os.path.join(ws, ".claude", "settings.json"), "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


def harness():
    return {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": WS_HOOK}]}]}}


def flat(settings):
    out = []
    for entry in settings.get("hooks", {}).get("PreToolUse", []):
        out += [(entry.get("matcher"), h["command"]) for h in entry["hooks"]]
    return out


class StartArgsWithWsTest(unittest.TestCase):
    def setUp(self):
        self.ws = os.path.join(_paths.tmpdir(), "x_ws")
        os.makedirs(self.ws)
        ws_settings(self.ws, harness())

    def test_claude_gets_add_dir_ws_and_one_merged_settings(self):
        a = hd.start_args("claude", "n", worker=True, edit_guard="EG", shell_guard="SG", ws=self.ws)
        self.assertEqual(a.count("--settings"), 1, a)
        self.assertEqual(a[a.index("--add-dir") + 1], self.ws)
        st = json.loads(a[a.index("--settings") + 1])
        self.assertIs(st["promptSuggestionEnabled"], False)
        hooks = flat(st)
        self.assertIn(("Bash", WS_HOOK), hooks)
        self.assertIn(("Bash", "SG"), hooks)
        self.assertIn((hd.EDIT_TOOLS_MATCHER, "EG"), hooks)

    def test_claude_without_guards_still_carries_the_ws_hooks(self):
        a = hd.start_args("claude", "n", ws=self.ws)
        self.assertEqual(a.count("--settings"), 1)
        st = json.loads(a[a.index("--settings") + 1])
        self.assertEqual(flat(st), [("Bash", WS_HOOK)])
        self.assertIs(st["promptSuggestionEnabled"], False)

    def test_unparsable_ws_settings_refuses_instead_of_dropping_hooks(self):
        ws_settings(self.ws, "{bad")
        with self.assertRaises(ValueError):
            hd.start_args("claude", "n", ws=self.ws)

    def test_missing_ws_settings_refuses(self):
        os.unlink(os.path.join(self.ws, ".claude", "settings.json"))
        with self.assertRaises(ValueError):
            hd.start_args("claude", "n", ws=self.ws)

    def test_codex_gets_project_root_markers_as_two_arguments(self):
        a = hd.start_args("codex", "n", ws=self.ws)
        i = a.index("-c")
        self.assertEqual(a[i + 1], MARKERS)
        self.assertIn("--no-daemon", a)

    def test_agy_gets_add_dir_ws(self):
        self.assertEqual(hd.start_args("agy", "n", ws=self.ws), ["--add-dir", self.ws])

    def test_remote_never_gets_local_harness_paths(self):
        with mock.patch.object(hd, "MACHINE", "Win"):
            for kind in ("codex", "agy"):
                a = hd.start_args(kind, "n", ws=self.ws)
                self.assertNotIn(self.ws, a, kind)
                self.assertNotIn(MARKERS, a, kind)
            a = hd.start_args("claude", "n", ws=self.ws)
            self.assertNotIn(self.ws, " ".join(a))

    def test_without_ws_args_are_unchanged(self):
        self.assertEqual(hd.start_args("claude", "n"), ["--permission-mode", "auto", "-n", "n", *hd.NO_SUGGEST_ARGS])
        self.assertEqual(hd.start_args("codex", "n"), ["-s", "workspace-write", "-a", "on-request", "--no-daemon", "-c", "check_for_update_on_startup=false",
                         "-c", "notice.hide_rate_limit_model_nudge=true"])
        self.assertEqual(hd.start_args("agy", "n"), [])


class EnsureAgentPassesWsTest(unittest.TestCase):
    def test_ws_from_the_cli_reaches_the_agent_start(self):
        tmp = _paths.tmpdir()
        ws = os.path.join(tmp, "x_ws")
        os.makedirs(ws)
        ws_settings(ws, harness())
        a = types.SimpleNamespace(name="i7-codex-builder", kind="codex", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                  cwd=ws, workspace="w1", model=None, effort=None, edit_guard=None, shell_guard=None,
                                  box=os.path.join(ws, ".box"), ws=ws)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(hd, "wait_shell_ready"), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        started = [c for c in calls if c[:2] == ("agent", "start")]
        self.assertTrue(started)
        self.assertIn(MARKERS, started[0])

    def test_cli_accepts_ws(self):
        import subprocess
        p = subprocess.run([sys.executable, "-I", hd.__file__, "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--ws", p.stdout)


class LeadRunPassesWsTest(unittest.TestCase):
    def test_every_worker_start_carries_ws(self):
        tmp = _paths.tmpdir()
        r, drive, _ = test_lead_run.make(tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        self.assertEqual(argv[argv.index("--ws") + 1], r.ws)


if __name__ == "__main__":
    unittest.main()
