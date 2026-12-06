import os
import sys
import unittest

import _paths  # noqa: F401
sys.path.insert(0, os.path.dirname(__file__))
import policy  # noqa: E402

WT = "/w/demo_ws/worktree/436/x"
BOX = "/w/demo_ws/.box"
CTX = {"worktree": WT, "box": BOX, "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
WRITES = [
    "cat <<'EOF' > impl.py\nx = 1\nEOF",
    "cat <<'EOF' >> impl.py\nx = 1\nEOF",
    "cat <<-'EOF' >impl.py\n\tx = 1\n\tEOF",
    f"cat <<'EOF' > {WT}/src/impl.py\nx = 1\nEOF",
    "cat <<'EOF' | tee impl.py\nx = 1\nEOF",
    "cat <<'EOF' && echo x > impl.py\nx = 1\nEOF",
    "cat > impl.py <<'EOF'\nx = 1\nEOF",
    "tee impl.py <<'EOF'\nx = 1\nEOF",
]
ROLES = ("reviewer", "researcher", "test_writer", "builder", "tester")


class HeredocMaskTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_redirect_after_quoted_heredoc_header_is_denied_for_every_role(self):
        for role in ROLES:
            for cmd in WRITES:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_reviewer_cannot_write_through_heredoc_redirect(self):
        v, why = self.d("cat <<'EOF' > x\nhello\nEOF", "reviewer")
        self.assertEqual(v, "deny")
        self.assertIn("apply_patch", why)

    def test_test_writer_cannot_write_implementation_through_heredoc_redirect(self):
        v, why = self.d("cat <<'EOF' > src/impl.py\ndef f():\n    return 1\nEOF", "test_writer")
        self.assertEqual(v, "deny")
        self.assertIn("apply_patch", why)

    def test_heredoc_body_text_is_still_data(self):
        cmd = f"cat <<'EOF' > {BOX}/i436-msg.txt\necho x > impl.py\nrm -rf /\nx | tee impl.py\nEOF"
        self.assertEqual(self.d(cmd, "builder"), ("allow", ""))

    def test_box_target_after_heredoc_header_is_allowed(self):
        self.assertEqual(self.d(f"cat <<'EOF' > {BOX}/i436-msg.txt\nfeat(x): y\nEOF", "builder"), ("allow", ""))


if __name__ == "__main__":
    unittest.main()
