import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))

from protect import decide


class ProtectHookTests(unittest.TestCase):
    def test_admin_merge(self):
        self.assertEqual(decide("gh pr create --title '含 --admin 的說明'"), ("allow", ""))
        self.assertEqual(decide("gh pr merge 157 --merge"), ("allow", ""))
        self.assertEqual(
            decide("GH_TOKEN=$(gh auth token --user example) gh -R org/repo pr merge 157 --admin"),
            ("deny", "禁止使用 --admin 合併"),
        )

    def test_protected_destinations(self):
        for command in (
            "git push origin feature/topic",
            "git push origin main:feature/topic",
            "git push origin refs/tags/main",
        ):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in (
            "git push origin agent",
            "git -c credential.helper= push origin 'HEAD:refs/heads/main'",
            "git push --repo=origin main",
            "git push --push-option value origin main",
            "git push origin --delete agent",
            "git push origin --all",
            "git push origin --mirror",
            "git push origin 'refs/heads/*:refs/heads/*'",
        ):
            with self.subTest(command=command):
                verdict, reason = decide(command)
                self.assertEqual(verdict, "deny")
                self.assertIn("主線", reason)

    def test_force_push(self):
        self.assertEqual(
            decide("git push --push-option +example origin feature/topic"), ("allow", "")
        )
        for command in (
            "git push --force origin feature/topic",
            "git push -vf origin feature/topic",
            "git push origin feature/topic --force-with-lease=feature/topic",
            "git push --repo origin +HEAD:feature/topic",
        ):
            with self.subTest(command=command):
                self.assertEqual(decide(command), ("deny", "禁止 force push"))

    def test_matching_branches(self):
        self.assertEqual(decide("git push origin :"), ("deny", "禁止可能包含主線的批次 push"))

    def test_api_write(self):
        self.assertEqual(decide("gh api -X GET repos/org/repo"), ("allow", ""))
        for command in (
            "gh api -X PATCH repos/org/repo",
            "gh api repos/org/repo --method=PUT",
            "gh api -XDELETE repos/org/repo",
            "gh api repos/org/repo -fprivate=true",
            "gh api repos/org/repo --input '<workdir>/payload.json'",
        ):
            with self.subTest(command=command):
                self.assertEqual(decide(command), ("deny", "gh api 只允許唯讀查詢"))

    def test_protected_api_endpoints(self):
        for command in (
            "gh api repos/org/rulesets",
            "gh api -H 'Example: repos/org/repo/rulesets' repos/org/repo",
        ):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in (
            "gh api repos/org/repo/rulesets",
            "gh api --method GET '/repos/org/repo/rulesets/9?includes_parents=true'",
            "gh api orgs/org/rulesets",
            "gh api repos/org/repo/branches/main/protection",
            "gh api repos/org/repo/settings",
        ):
            with self.subTest(command=command):
                self.assertEqual(decide(command), ("deny", "禁止存取 ruleset 與分支保護等設定"))
