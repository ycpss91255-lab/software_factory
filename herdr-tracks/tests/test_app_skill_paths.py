import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, install_harness

import tool_paths

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
CHECKOUT_SKILLS = os.path.abspath(os.path.join(HERE, "..", "..", ".agents", "skills"))
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


class AppSkillPathsTest(WsCase):
    def setUp(self):
        super().setUp()
        install_harness(self.ws)
        self.app = os.path.join(self.ws, ".herdr-tracks", "app")

    def test_body_lint_from_the_app_shows_the_template_on_failure(self):
        body = os.path.join(self.tmp, "pr.md")
        with open(body, "w", encoding="utf-8") as f:
            f.write("沒有任何段落\n")
        p = subprocess.run([sys.executable, "-I", os.path.join(self.app, "gates", "body_lint.py"), "pr", body],
                           capture_output=True, text=True, env=ENV, timeout=60)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertNotIn("範本不存在", p.stdout)
        with open(os.path.join(self.ws, ".agents", "skills", "tdd-workflow", "templates", "pr.md"), encoding="utf-8") as f:
            self.assertIn(f.read().strip().splitlines()[0], p.stdout)

    def test_decisions_refs_default_from_the_app_is_the_ws_skill(self):
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import decisions; "
                "print(json.dumps(decisions.REFS_DIR))")
        p = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(self.app, "use")],
                           capture_output=True, text=True, env=ENV, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        refs = json.loads(p.stdout)
        self.assertEqual(os.path.realpath(refs),
                         os.path.realpath(os.path.join(self.ws, ".agents", "skills", "tdd-workflow", "references")))

    def test_ghscan_default_roots_from_the_app_include_the_ws_skill(self):
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import ghscan; "
                "print(json.dumps(ghscan.default_roots()))")
        p = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(self.app, "use")],
                           capture_output=True, text=True, env=ENV, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        roots = [os.path.realpath(r) for r in json.loads(p.stdout)]
        self.assertIn(os.path.realpath(os.path.join(self.ws, ".agents", "skills")), roots)
        self.assertIn(os.path.realpath(self.app), roots)

    def test_ghscan_default_scan_from_the_app_reports_a_skill_gh_call(self):
        skill = os.path.join(self.ws, ".agents", "skills", "tdd-workflow", "probe-643.md")
        with open(skill, "w", encoding="utf-8") as f:
            f.write("run:\n```\ngh pr list\n```\n")
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import ghscan; "
                "print(json.dumps([p for p, _, _ in ghscan.scan_default()]))")
        p = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(self.app, "use")],
                           capture_output=True, text=True, env=ENV, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(os.path.realpath(skill), [os.path.realpath(x) for x in json.loads(p.stdout)])


class CheckoutSkillPathsTest(unittest.TestCase):
    def test_checkout_keeps_the_repo_skill_directory(self):
        self.assertEqual(os.path.realpath(tool_paths.skills_dir()), os.path.realpath(CHECKOUT_SKILLS))

    def test_checkout_ghscan_default_roots_keep_the_repo_skill_directory(self):
        import ghscan
        self.assertIn(os.path.realpath(CHECKOUT_SKILLS), [os.path.realpath(r) for r in ghscan.default_roots()])

    def test_checkout_body_lint_and_decisions_point_at_the_repo_skill(self):
        import body_lint
        import decisions
        self.assertTrue(os.path.isfile(os.path.join(body_lint.TEMPLATES, "pr.md")))
        self.assertTrue(os.path.isdir(decisions.REFS_DIR))


if __name__ == "__main__":
    unittest.main()
