import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

WS = "/w/demo_ws"
WT = f"{WS}/worktree/395/x"
CTX = {"worktree": WT, "box": f"{WS}/.box", "ws": WS}
CWD = f"{WS}/src"
SHA = "0123456789abcdef0123456789abcdef01234567"
REPLAY = (f"python3 -I {WS}/src/herdr-tracks/tools/accept.py --replay --worktree {WT} --branch feat/395-x"
          f" --base origin/agent --box {WS}/.box")
PILOT_A_SPEC_R2 = (
    "set -o pipefail\n"
    f"review_snapshot=$(mktemp -d {WS}/.box/spec-r2.XXXXXXXX) || exit\n"
    "trap 'rm -r -- \"$review_snapshot\"' EXIT\n"
    "for entry in cfa4ff4:fa87915:test_accepts_verified_escalation"
    " 4eba7b8:fa87915:test_rejects_malformed_line b6fc2ce:fa87915:test_rejects_unknown_type; do\n"
    "  IFS=: read -r red green name <<< \"$entry\"\n"
    "  git archive \"$red\" | tar -x -C \"$review_snapshot\"\n"
    "  (cd \"$review_snapshot\" && python3 -I -m unittest discover -s herdr-tracks/tests -k \"$name\")\n"
    "done"
)
ALLOWED = [REPLAY, f"{REPLAY} --head {SHA}"]
ACCEPT_DENIED = [
    f"python3 -I {WS}/src/herdr-tracks/tools/accept.py --pr 12",
    f"GH_TOKEN=$(gh auth token --user rev) python3 -I {WS}/src/herdr-tracks/tools/accept.py --pr 12",
    "python3 -I herdr-tracks/tools/accept.py --branch feat/395-x --base origin/agent",
    f"python3 -I {WS}/src/herdr-tracks/tools/accept.py --replay --worktree {WT} --branch feat/395-x --base origin/agent",
    f"{REPLAY} --pr 12",
    f"{REPLAY} --head HEAD",
    f"python3 -I {WT}/herdr-tracks/tools/accept.py --worktree {WT} --replay --branch feat/395-x"
    f" --base origin/agent --box {WS}/.box",
]
SNAPSHOT_DENIED = [
    PILOT_A_SPEC_R2,
    f"snap=$(mktemp -d {WS}/.box/spec.XXXX)",
    f"mktemp -d {WS}/.box/spec.XXXX",
    f"git worktree add --detach {WS}/worktree/395/verify {SHA}",
    f"git -C {WT} worktree add --detach {WS}/.box/v {SHA}",
    f"git archive {SHA} | tar -x -C {WS}/.box/snap",
    f"git -C {WT} archive --format=tar {SHA}",
]
MENTIONS = [
    "grep -n mktemp herdr-tracks/policy.default.toml",
    'git log --oneline --grep "accept.py --replay"',
    "rg -n 'git worktree add' herdr-tracks/use",
]


class ReplayPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, role, cmd):
        return policy.decide_command(self.pol, role, cmd, CTX, CWD)

    def test_reviewer_and_tester_may_run_the_fixed_replay_entry(self):
        for role in ("reviewer", "tester"):
            for cmd in ALLOWED:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(role, cmd), ("allow", ""))

    def test_other_accept_forms_are_denied_with_the_fixed_entry_in_the_reason(self):
        for role in ("reviewer", "tester"):
            for cmd in ACCEPT_DENIED:
                with self.subTest(role=role, cmd=cmd):
                    verdict, why = self.d(role, cmd)
                    self.assertEqual(verdict, "deny")
                    self.assertIn("accept.py --replay --worktree", why)
                    self.assertIn("policy.default.toml", why)

    def test_hand_built_snapshot_shells_are_denied_pointing_to_accept(self):
        for role in ("reviewer", "tester"):
            for cmd in SNAPSHOT_DENIED:
                with self.subTest(role=role, cmd=cmd):
                    verdict, why = self.d(role, cmd)
                    self.assertEqual(verdict, "deny")
                    self.assertIn("accept.py --replay", why)

    def test_builder_accept_pr_deny_is_unchanged(self):
        verdict, why = self.d("builder", f"python3 -I {WS}/src/herdr-tracks/tools/accept.py --pr 12")
        self.assertEqual(verdict, "deny")
        self.assertIn("真實 PR", why)

    def test_mentions_are_not_denied(self):
        for role in ("reviewer", "tester"):
            for cmd in MENTIONS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertNotEqual(self.d(role, cmd)[0], "deny")


if __name__ == "__main__":
    unittest.main()
