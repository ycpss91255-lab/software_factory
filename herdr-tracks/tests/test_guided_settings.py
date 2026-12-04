"""引導式設定的檢查與寫入位置（#252）：固定腳本以 <ws>/.herdr-tracks/settings/<key>.json 判定是否已有答案；
寫入沿用 init 的同意、不覆蓋、outside-git 規則；答案寫入前再驗證一次。"""
import json
import os
import subprocess
import unittest

from init_helpers import WsCase, init, snapshot

import guided


def slug(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("只能是小寫英數")
    return v


Q = guided.Question("demo-q", "demo_q", "題目", "說明", slug)
Q2 = guided.Question("demo-r", "demo_r", "題目二", "說明二", slug)


class SettingsTest(WsCase):
    def ctx(self, consent=True):
        return init.Context(self.ws, self.home, consent)

    def path(self, key="demo_q"):
        return os.path.join(self.ws, ".herdr-tracks", "settings", key + ".json")

    def test_settings_path_is_under_ws_dot_herdr_tracks_settings(self):
        self.assertEqual(guided.settings_path(self.ws, "demo_q"), self.path())
        with self.assertRaises(init.InitError):
            guided.settings_path(self.ws, "../escape")

    def test_status_is_missing_until_answered_then_done(self):
        st = guided.status(self.ctx(None), [Q, Q2])
        self.assertEqual(st.state, "missing")
        self.assertIn("demo_q", st.detail)
        guided.write_answers(self.ctx(), [(Q, "abc")])
        self.assertEqual(json.load(open(self.path()))["value"], "abc")
        st = guided.status(self.ctx(None), [Q, Q2])
        self.assertEqual(st.state, "missing")
        self.assertNotIn("demo_q", st.detail)
        self.assertIn("demo_r", st.detail)
        guided.write_answers(self.ctx(), [(Q2, "xyz")])
        self.assertEqual(guided.status(self.ctx(None), [Q, Q2]).state, "done")

    def test_write_without_consent_is_refused_and_leaves_nothing(self):
        before = snapshot(self.tmp)
        for consent in (None, False, "y", 1):
            with self.assertRaises(init.ConsentRequired):
                guided.write_answers(self.ctx(consent), [(Q, "abc")])
        self.assertEqual(snapshot(self.tmp), before)

    def test_invalid_value_is_refused_at_write_time_too(self):
        before = snapshot(self.tmp)
        with self.assertRaises(ValueError):
            guided.write_answers(self.ctx(), [(Q, "Bad Value")])
        self.assertEqual(snapshot(self.tmp), before)

    def test_existing_answer_is_never_overwritten(self):
        guided.write_answers(self.ctx(), [(Q, "first")])
        with self.assertRaises(init.InitError):
            guided.write_answers(self.ctx(), [(Q, "second")])
        self.assertEqual(json.load(open(self.path()))["value"], "first")

    def test_batch_is_all_or_nothing_on_validation(self):
        before = snapshot(self.tmp)
        with self.assertRaises(ValueError):
            guided.write_answers(self.ctx(), [(Q, "good"), (Q2, "Bad Value")])
        self.assertEqual(snapshot(self.tmp), before)

    def test_corrupt_or_invalid_existing_answer_is_conflict_not_overwritten(self):
        os.makedirs(os.path.dirname(self.path()))
        for body in ("{not json", json.dumps({"key": "demo_q", "value": "Bad Value"}), json.dumps([1])):
            with open(self.path(), "w") as f:
                f.write(body)
            st = guided.status(self.ctx(None), [Q])
            self.assertEqual(st.state, "conflict", body)
            with self.assertRaises(init.InitError):
                guided.write_answers(self.ctx(), [(Q, "abc")])
            self.assertEqual(open(self.path()).read(), body)

    def test_ws_inside_git_worktree_is_refused(self):
        repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        ws = os.path.join(repo, "demo_ws")
        os.makedirs(ws)
        with self.assertRaises(init.UnsafeLocation):
            guided.write_answers(init.Context(ws, self.home, True), [(Q, "abc")])
        self.assertFalse(os.path.exists(os.path.join(ws, ".herdr-tracks")))

    def test_demo_item_check_reads_the_settings_files(self):
        init.reset_registry()
        self.addCleanup(init.reset_registry)
        demo = [i for i in init.items() if i.name == "guided-demo"][0]
        self.assertEqual(init.evaluate(demo, self.ctx(None)).state, "missing")
        guided.write_answers(self.ctx(), [(demo.questions[0], "demo")])
        self.assertEqual(init.evaluate(demo, self.ctx(None)).state, "done")


if __name__ == "__main__":
    unittest.main()
