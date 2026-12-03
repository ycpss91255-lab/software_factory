import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))


class ProtectHookTests(unittest.TestCase):
    def test_push_repo_option(self):
        from protect import decide

        for option in ("--repo=example", "--repo example"):
            with self.subTest(option=option):
                self.assertEqual(decide(f"git push {option} feature/topic"), ("allow", ""))
                self.assertEqual(decide(f"git push {option} main")[0], "deny")
                self.assertEqual(decide(f"git push {option} HEAD:refs/heads/agent")[0], "deny")
                self.assertIn("force", decide(f"git push {option} +HEAD:feature/topic")[1])

    def test_bulk_push(self):
        from protect import decide

        for option in ("--all", "--mirror", "--branches"):
            with self.subTest(option=option):
                verdict, reason = decide(f"git push {option}")
                self.assertEqual(verdict, "deny")
                self.assertIn("主線", reason)

    def test_git_global_options(self):
        from protect import decide

        for option in ("--no-pager", "-p", "--namespace=example", "--namespace example"):
            with self.subTest(option=option):
                self.assertEqual(decide(f"git {option} push origin feature/topic"), ("allow", ""))
                self.assertEqual(decide(f"git {option} push origin main")[0], "deny")

    def test_gh_global_repo_option(self):
        from protect import decide

        for option in ("-R org/repo", "--repo org/repo", "--repo=org/repo"):
            with self.subTest(option=option):
                self.assertEqual(decide(f"gh {option} pr merge 157 --merge"), ("allow", ""))
                self.assertIn("--admin", decide(f"gh {option} pr merge 157 --admin")[1])
                self.assertIn("設定", decide(f"gh {option} api repos/org/repo/rulesets")[1])

    def test_admin_merge(self):
        from protect import decide

        self.assertEqual(decide("gh pr create --title '含 --admin 的說明'"), ("allow", ""))
        self.assertEqual(decide("gh pr merge 157 --merge"), ("allow", ""))
        verdict, reason = decide("GH_TOKEN=$(gh auth token --user <user>) gh pr merge 157 --admin")
        self.assertEqual(verdict, "deny")
        self.assertIn("--admin", reason)
        self.assertNotIn("<user>", reason)

    def test_branches(self):
        from protect import decide

        for command in ('git push origin feature/topic', 'git push origin main:feature/topic', 'git push origin feature/main'):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in ('git push origin agent', "git push origin 'HEAD:refs/heads/main'", 'git -c credential.helper= push origin main'):
            verdict, reason = decide(command)
            self.assertEqual(verdict, "deny", command)
            self.assertIn('主線', reason)
            self.assertNotIn("<workdir>", reason)

    def test_force(self):
        from protect import decide

        for command in ('git push origin feature/topic',):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in ('git push --force origin feature/topic', 'git push -f origin feature/topic', 'git push --force-with-lease=feature/topic origin feature/topic', 'git push origin +HEAD:feature/topic'):
            verdict, reason = decide(command)
            self.assertEqual(verdict, "deny", command)
            self.assertIn('force', reason)
            self.assertNotIn("<workdir>", reason)

    def test_api_write(self):
        from protect import decide

        for command in ('gh api repos/org/repo', 'gh api -X GET repos/org/repo'):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in ('gh api -X PATCH repos/org/repo', 'gh api repos/org/repo --method=PUT', 'gh api repos/org/repo -f private=true', "gh api repos/org/repo --input '<workdir>/payload.json'"):
            verdict, reason = decide(command)
            self.assertEqual(verdict, "deny", command)
            self.assertIn('唯讀', reason)
            self.assertNotIn("<workdir>", reason)

    def test_rulesets(self):
        from protect import decide

        for command in ('gh api repos/org/rulesets',):
            self.assertEqual(decide(command), ("allow", ""), command)
        for command in ('gh api repos/org/repo/rulesets', "gh api -X GET '/repos/org/repo/rulesets/2?includes_parents=true'", 'gh api repos/org/repo/branches/main/protection', 'gh api orgs/org/rulesets', 'gh api repos/org/repo/settings'):
            verdict, reason = decide(command)
            self.assertEqual(verdict, "deny", command)
            self.assertIn('設定', reason)
            self.assertNotIn("<workdir>", reason)
