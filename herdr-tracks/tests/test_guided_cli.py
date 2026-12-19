import io
import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, init, snapshot

import guided

TOOL = os.path.join(os.path.dirname(__file__), "run_with_demo.py")


def nonempty(v):
    if not v.strip():
        raise ValueError("空")
    return v.strip()


class PendingListTest(WsCase):
    def items(self):
        q = guided.Question("qa", "key_a", "問題甲", "說明甲", nonempty, default="dflt")
        return [guided.question_item("one", 1, [q], "要回答嗎？")]

    def test_pending_list_has_everything_needed_to_answer_later_and_applies_no_default(self):
        rows = guided.pending_list(self.ws, self.home, self.items())
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["item"], r["id"], r["key"]), ("one", "qa", "key_a"))
        for k in ("prompt", "help", "default", "path"):
            self.assertIn(k, r)
        self.assertEqual(r["default"], "dflt")
        self.assertEqual(r["path"], guided.settings_path(self.ws, "key_a"))
        self.assertFalse(os.path.exists(r["path"]))

    def test_answered_questions_are_not_listed(self):
        guided.write_answers(init.Context(self.ws, self.home, True), [(self.items()[0].questions[0], "abc")])
        self.assertEqual(guided.pending_list(self.ws, self.home, self.items()), [])

    def test_session_refuses_a_non_tty_input_without_reading_or_writing(self):
        class Spy(io.StringIO):
            reads = 0

            def readline(self, *a):
                Spy.reads += 1
                return super().readline(*a)
        before = snapshot(self.tmp)
        with self.assertRaises(guided.NotInteractive) as cm:
            guided.session(self.ws, Spy("abc\ny\n"), io.StringIO(), home=self.home, items=self.items(), env={})
        self.assertIn("TTY", str(cm.exception))
        self.assertEqual(Spy.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)


class CliNoTtyTest(WsCase):
    def go(self, *args, expect=3, stdin="", env=None):
        e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
        e.update(env or {})
        p = subprocess.run([sys.executable, "-I", TOOL, "guided", "--ws", self.ws, "--home", self.home, *args],
                           input=stdin, capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p.stdout, p.stderr

    def test_no_tty_prints_pending_questions_as_text_and_exits_3_without_writing(self):
        before = snapshot(self.tmp)
        out, _ = self.go()
        self.assertEqual(snapshot(self.tmp), before)
        for needle in ("guided-demo", "demo-label", "替這個工作區取一個短標籤", "TTY", "guided.py --ws"):
            self.assertIn(needle, out)

    def test_no_tty_json_lists_the_questions_with_fixed_exit_code(self):
        out, _ = self.go("--json")
        d = json.loads(out)
        self.assertEqual(d["exit_code"], 3)
        self.assertEqual([r["id"] for r in d["pending"]],
                         ["issue-lint-since", "target-repo", "herdr-space", "workspace-code", "demo-label"])
        self.assertIsNone(d["pending"][0]["default"])
        self.assertIsNone(d["pending"][1]["default"])
        self.assertEqual(d["pending"][2]["default"], "demo_ws")
        self.assertEqual(d["pending"][3]["default"], "demo")
        self.assertEqual(d["pending"][4]["default"], "demo")
        self.assertIn("guided.py", d["answer_with"])

    def test_piped_answers_are_ignored_not_used(self):
        before = snapshot(self.tmp)
        self.go(stdin="myws\ny\n")
        self.assertEqual(snapshot(self.tmp), before)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks")))

    def test_nothing_pending_exits_0(self):
        import guided_demo
        item = guided_demo.demo_item()
        lint = [i for i in init.items() if i.name == "issue-lint-since"][0]
        tgt = [i for i in init.items() if i.name == "target-repo"][0]
        subprocess.run(["git", "init", "-q", os.path.join(self.ws, "src")], check=True)
        guided.write_answers(init.Context(self.ws, self.home, True), [(item.questions[0], "demo"), (lint.questions[0], "242"),
                                                                    (tgt.questions[0], "src")])
        out, _ = self.go("--json")
        self.assertEqual([r["id"] for r in json.loads(out)["pending"]], ["herdr-space", "workspace-code"])
        with open(guided.settings_path(self.ws, "workspace_code"), "w", encoding="utf-8") as f:
            json.dump({"key": "workspace_code", "value": "demo"}, f)
        out, _ = self.go("--json")
        self.assertEqual([r["id"] for r in json.loads(out)["pending"]], ["herdr-space"])
        with open(guided.settings_path(self.ws, "herdr_space"), "w", encoding="utf-8") as f:
            json.dump({"key": "herdr_space", "value": "demo_ws"}, f)
        out, _ = self.go(expect=0)
        self.assertIn("No pending questions", out)

    def test_ws_must_exist_and_be_outside_git(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "guided", "--ws", os.path.join(self.tmp, "nope")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
