import json
from pathlib import Path

from init_helpers import WsCase
from test_lead_run import RESOLVED
import guided
import lead_run


def configure_code(ws, code):
    path = Path(guided.settings_path(ws, "workspace_code"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"key": "workspace_code", "value": code}), encoding="utf-8")


class RoleNames(WsCase):
    def runner(self, code, issue=680):
        ws = str(Path(self.tmp, code + "_ws"))
        configure_code(ws, code)
        resolved = dict(RESOLVED, accounts=dict(RESOLVED["accounts"], test_writer="tw", final_reviewer="fin"),
                        chain={"test_writers": ["codex"], "final_review": "claude"})
        return lead_run.Runner(None, None, None, None, resolved, issue, "demo", "o/r", ws, ws,
                               str(Path(ws, ".box")), "driver", "w1")

    def test_same_issue_has_distinct_role_names(self):
        for code in ("sf", "base"):
            with self.subTest(code=code):
                runner = self.runner(code)
                roles = ("test-writer", "builder", "review-spec", "review-standards", "tester", "review-final")
                self.assertCountEqual([step["name"] for step in runner.steps()],
                                      [f"{code}-i680-{role}" for role in roles])
                self.assertEqual(runner.reviewer_name("spec", 2), f"{code}-i680-review-spec-r2")

    def test_round_ten_at_name_limit(self):
        self.assertEqual(self.runner("base", 99999).reviewer_name("standards", 10),
                         "base-i99999-review-standards-r10")
        with self.assertRaises(ValueError):
            self.runner("abcde", 99999).reviewer_name("standards", 10)

    def test_invalid_saved_code_cannot_form_name(self):
        for code in ("", "abcdef", "SF", "-sf", "s.f", "s-f", "s_f"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.runner(code).builder_name()

    def test_numeric_initial_is_valid(self):
        for code in ("7", "9abc0"):
            with self.subTest(code=code):
                try:
                    name = self.runner(code).builder_name()
                except ValueError as exc:
                    self.fail(f"{code} 應可組名：{exc}")
                self.assertEqual(name, f"{code}-i680-builder")
