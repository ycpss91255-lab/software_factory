import os
import re
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402

SHA = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
ACCEPT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(lead_run.__file__)), os.pardir, "tools",
                                       "accept.py"))
ROLES = {"spec": "reviewer", "standards": "reviewer", "tester": "tester", "final": "reviewer"}


class ReplayTaskTextTest(unittest.TestCase):
    def setUp(self):
        self.r, _, _ = tlr.make(_paths.tmpdir())
        self.r.ctx.update(pr=12, round=2, head=SHA)

    def expected(self, head=SHA):
        r = self.r
        cmd = (f"python3 -I {ACCEPT} --replay --worktree {r.wt_path} --branch {r.branch} --base origin/{r.base}"
               f" --box {r.box}")
        return f"{cmd} --head {head}" if head else cmd

    def tasks(self):
        return {"spec": self.r.review_task("spec", 12), "standards": self.r.review_task("standards", 12),
                "tester": self.r.review_task("tester", 12), "final": self.r.final_task(2, [], {})}

    def test_reviewers_and_acceptance_tester_get_the_literal_replay_command(self):
        for name, t in self.tasks().items():
            with self.subTest(task=name):
                self.assertIn(self.expected(), t)

    def test_the_command_in_the_task_is_allowed_by_policy_for_that_role(self):
        pol = policy.load()
        ctx = {"worktree": self.r.wt_path, "box": self.r.box, "ws": self.r.ws}
        for name, t in self.tasks().items():
            with self.subTest(task=name):
                found = re.search(rf"python3 -I {re.escape(ACCEPT)} --replay[^\n；，（]*?--head [0-9a-f]{{40}}", t)
                self.assertIsNotNone(found, "任務沒有 accept.py --replay 指令")
                self.assertEqual(policy.decide_command(pol, ROLES[name], found.group(0), ctx, self.r.cwd),
                                 ("allow", ""))

    def configured_commands(self):
        os.makedirs(self.r.ws, exist_ok=True)
        self.r.config = os.path.join(self.r.ws, "settings.toml")
        with open(self.r.config, "w", encoding="utf-8") as settings:
            settings.write("[test]\n")
        ctx = {"worktree": self.r.wt_path, "box": self.r.box, "ws": self.r.ws, "config": self.r.config}
        for name, task in self.tasks().items():
            found = re.search(rf"python3 -I {re.escape(ACCEPT)} --replay[^\n]*", task)
            self.assertIsNotNone(found, name)
            self.assertEqual(found.group(), f"{self.expected()} --config {self.r.config}", name)
            yield name, found.group(), ctx

    def test_configured_replay_policy(self):
        pol = policy.load()
        for name, command, ctx in self.configured_commands():
            with self.subTest(task=name):
                self.assertEqual(policy.decide_command(pol, ROLES[name], command, ctx, self.r.cwd),
                                 ("allow", ""))
            for invalid in (command.replace(self.r.config, "settings.toml"),
                            f"{command} --config {self.r.config}"):
                with self.subTest(task=name, command=invalid):
                    self.assertEqual(policy.decide_command(pol, ROLES[name], invalid, ctx, self.r.cwd)[0],
                                     "deny")

    def test_policy_denies_replaced_replay_config(self):
        pol = policy.load()
        for name, command, ctx in self.configured_commands():
            alternate = os.path.join(self.r.ws, "alternate.toml")
            with open(alternate, "w", encoding="utf-8") as settings:
                settings.write("")
            replaced = command.replace(self.r.config, alternate)
            with self.subTest(task=name):
                self.assertEqual(policy.decide_command(pol, ROLES[name], replaced, ctx, self.r.cwd)[0],
                                 "deny")

    def test_policy_checks_config_from_dispatch_record(self):
        pol = policy.load()
        ctx = {"worktree": self.r.wt_path, "box": self.r.box, "ws": self.r.ws}
        for name, command, _ in self.configured_commands():
            alternate = os.path.join(self.r.ws, "alternate.toml")
            with open(alternate, "w", encoding="utf-8") as settings:
                settings.write("")
            with self.subTest(task=name):
                self.assertEqual(policy.decide_command(pol, ROLES[name], command, ctx, self.r.cwd),
                                 ("allow", ""))
            option = f" --config {self.r.config}"
            for invalid in (command.replace(self.r.config, alternate),
                            command.replace(self.r.config, "settings.toml"),
                            command.replace(option, ""),
                            f"{command}{option}"):
                with self.subTest(task=name, command=invalid):
                    self.assertEqual(policy.decide_command(pol, ROLES[name], invalid, ctx, self.r.cwd)[0],
                                     "deny")

    def test_acceptance_tester_no_longer_opens_its_own_verify_worktree(self):
        t = self.r.review_task("tester", 12)
        self.assertNotIn("第二層 slug 用 verify", t)
        self.assertNotIn("另開一個乾淨的 worktree", t)

    def test_without_a_bound_head_the_command_has_no_head(self):
        self.r.ctx.pop("head")
        t = self.r.review_task("spec", 12)
        self.assertIn(self.expected(head=None), t)
        self.assertNotIn(self.expected(head=None) + " --head", t)


if __name__ == "__main__":
    unittest.main()
