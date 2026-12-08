import io
import json
import os
import subprocess
import unittest

from init_helpers import WsCase, init, snapshot

import guided
import target

NAME = "target-repo"
KEY = "target_dir"


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def git_init(path):
    os.makedirs(path, exist_ok=True)
    subprocess.run(["git", "init", "-q", path], check=True)


class TargetRepoQuestionTest(WsCase):
    def setUp(self):
        super().setUp()
        init.reset_registry()
        self.addCleanup(init.reset_registry)

    def item(self):
        return [i for i in init.items() if i.name == NAME][0]

    def session(self, text):
        out = io.StringIO()
        res = guided.session(self.ws, FakeTTY(text), out, home=self.home, items=[self.item()], env={})
        return res, out.getvalue()

    def recorded(self):
        with open(guided.settings_path(self.ws, KEY), encoding="utf-8") as f:
            return json.load(f)["value"]

    def test_is_a_required_guided_item(self):
        it = self.item()
        self.assertEqual([q.key for q in it.questions], [KEY])
        import init_contract
        self.assertIn(NAME, init_contract.REQUIRED_ITEMS)

    def test_src_repo_is_offered_and_enter_uses_it(self):
        git_init(os.path.join(self.ws, "src"))
        res, out = self.session("\ny\n")
        self.assertIn(os.path.join(self.ws, "src"), out)
        self.assertEqual(res["answered"], ["target-repo"])
        self.assertEqual(self.recorded(), "src")
        self.assertEqual(target.path(self.ws), os.path.join(self.ws, "src"))

    def test_answering_another_repo_uses_it(self):
        git_init(os.path.join(self.ws, "src"))
        git_init(os.path.join(self.ws, "app"))
        self.session("app\ny\n")
        self.assertEqual(self.recorded(), "app")
        self.assertEqual(target.path(self.ws), os.path.join(self.ws, "app"))

    def test_without_src_there_is_no_default_and_an_answer_is_required(self):
        git_init(os.path.join(self.ws, "app"))
        q = self.item().questions[0]
        self.assertIsNone(guided.default_for(q, self.ws))
        res, out = self.session("\napp\ny\n")
        self.assertEqual(self.recorded(), "app")

    def test_path_that_is_not_a_git_repo_is_refused(self):
        os.makedirs(os.path.join(self.ws, "plain"))
        git_init(os.path.join(self.ws, "app"))
        res, out = self.session("plain\napp\ny\n")
        self.assertIn("git", out)
        self.assertEqual(self.recorded(), "app")

    def test_write_answers_refuses_a_non_repo_even_without_the_prompt(self):
        os.makedirs(os.path.join(self.ws, "plain"))
        q = self.item().questions[0]
        before = snapshot(self.tmp)
        with self.assertRaises((ValueError, init.InitError)):
            guided.write_answers(init.Context(self.ws, self.home, True), [(q, "plain")])
        self.assertEqual(snapshot(self.tmp), before)

    def test_values_outside_ws_or_reserved_are_refused(self):
        q = self.item().questions[0]
        for bad in ("../x", "/abs", "a/b", ".herdr-tracks", "worktree", ".box", ".agents", ".claude", ".codex", ""):
            with self.assertRaises(ValueError, msg=bad):
                q.validate(bad)

    def test_record_pointing_at_a_non_repo_is_a_conflict(self):
        os.makedirs(os.path.join(self.ws, ".herdr-tracks", "settings"))
        with open(guided.settings_path(self.ws, KEY), "w", encoding="utf-8") as f:
            json.dump({"key": KEY, "value": "gone"}, f)
        plan = init.run(self.ws, home=self.home, only=[NAME])
        self.assertEqual(plan["items"][0]["state"], "conflict")

    def test_without_tty_it_is_listed_as_pending_and_nothing_is_guessed(self):
        git_init(os.path.join(self.ws, "src"))
        before = snapshot(self.tmp)
        rows = guided.pending_list(self.ws, self.home, [self.item()])
        self.assertEqual([r["key"] for r in rows], [KEY])
        self.assertEqual(snapshot(self.tmp), before)


class TargetPathTest(WsCase):
    def write(self, value):
        os.makedirs(os.path.join(self.ws, ".herdr-tracks", "settings"), exist_ok=True)
        with open(os.path.join(self.ws, ".herdr-tracks", "settings", KEY + ".json"), "w", encoding="utf-8") as f:
            json.dump({"key": KEY, "value": value}, f)

    def test_without_a_record_it_is_src(self):
        self.assertEqual(target.path(self.ws), os.path.join(self.ws, "src"))
        self.assertEqual(target.name(self.ws), "src")

    def test_record_is_used(self):
        self.write("repo")
        self.assertEqual(target.path(self.ws), os.path.join(self.ws, "repo"))

    def test_invalid_record_raises_instead_of_falling_back(self):
        self.write("../elsewhere")
        with self.assertRaises(ValueError):
            target.path(self.ws)


if __name__ == "__main__":
    unittest.main()
