import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


GUARD = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
TOKEN = "GH_TOKEN=$(gh auth token --user a) "
SECTIONS = {
    "任務目標": "允許建立 issue",
    "內容": "調整建立 issue 的角色限制",
    "Root cause": "角色受限於 `herdr-tracks/policy.default.toml:165`",
    "最小範例": "執行 gh issue create 被拒，見 `herdr-tracks/policy.default.toml:165`",
    "Test seams": "- 介面：herdr-tracks/hooks/policy_guard.py｜抓得到：開單遭拒｜抓不到：標題正確性",
    "驗收標準": "- [ ] 允許建立 issue",
    "相關": "上層：#1148",
}


class CoordinatorIssueCreate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name)
        self.box = self.ws / ".box"
        self.box.mkdir()
        self.body = self.box / "issue.md"
        self.write_body()
        self.create = "gh issue create -R o/r --title t"
        self.file_arg = "--body-file " + shlex.quote(str(self.body))
        self.command = f"{self.create} --label bug {self.file_arg}"

    def write_body(self, missing=()):
        self.body.write_text("\n\n".join(
            f"## {title}\n\n{body}" for title, body in SECTIONS.items() if title not in missing
        ), encoding="utf-8")

    def guard(self, command, role="coordinator"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_ROLE=role, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=str(self.ws),
                   HERDR_TRACKS_BOX=str(self.box), HERDR_TRACKS_REPO="o/r")
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "cwd": str(self.ws), "tool_input": {"command": TOKEN + command}}
        return subprocess.run([sys.executable, "-I", str(GUARD)], cwd=self.ws, env=env,
                              input=json.dumps(event), capture_output=True, text=True)

    def test_subordinate_roles_cannot_create_or_override_role(self):
        for role in ("lead", "supervisor", "builder", "tester", "test_writer", "reviewer", "researcher"):
            for prefix in ("", "HERDR_TRACKS_ROLE=coordinator ", "HERDR_TRACKS_ROLE=admin "):
                with self.subTest(role=role, prefix=prefix):
                    result = self.guard(prefix + self.command, role)
                    self.assertEqual(result.returncode, 2, result.stderr)

    def test_repo_position_preserves_close_read_and_create_checks(self):
        for option in ("-R o/r", "--repo o/r", "--repo=o/r"):
            for kind in ("issue", "pr"):
                for command in (f"gh {kind} {option} close 5", f"gh {option} {kind} close 5",
                                f"gh {kind} close 5 {option}"):
                    with self.subTest(command=command):
                        result = self.guard(command)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn("關閉", result.stderr)
                for action in ("view 5", "list", "status"):
                    with self.subTest(kind=kind, option=option, action=action):
                        result = self.guard(f"gh {kind} {option} {action}")
                        self.assertEqual(result.returncode, 0, result.stderr)
            with self.subTest(option=option):
                command = f"gh issue {option} create --title t --label bug {self.file_arg}"
                self.write_body()
                result = self.guard(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.write_body(missing=["驗收標準"])
                result = self.guard(command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("驗收標準", result.stderr)

    def test_repo_before_action_preserves_content_restrictions(self):
        for kind in ("issue", "pr"):
            for option in ("", "-R o/r ", "--repo o/r ", "--repo=o/r "):
                for action in ("edit 5 --title changed", f"comment 5 --edit-last {self.file_arg}",
                               "comment 5 --delete-last --yes"):
                    with self.subTest(kind=kind, option=option, action=action):
                        result = self.guard(f"gh {kind} {option}{action}")
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn("不得編輯", result.stderr)

    def test_coordinator_cannot_close_or_merge(self):
        for command in ("gh issue close 5", "gh pr close 5", "gh pr merge 5 --merge"):
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 2, result.stderr)

    def test_missing_bug_sections(self):
        for missing in [[title] for title in SECTIONS] + [list(SECTIONS)]:
            with self.subTest(missing=missing):
                self.write_body(missing)
                result = self.guard(self.command)
                self.assertEqual(result.returncode, 2, result.stderr)
                for title in missing:
                    self.assertIn(title, result.stderr)

    def test_missing_create_options(self):
        for args, missing in ((self.file_arg, ["--label"]), ("--label bug", ["--body-file"]),
                              ("", ["--label", "--body-file"])):
            with self.subTest(args=args):
                result = self.guard(f"{self.create} {args}")
                self.assertEqual(result.returncode, 2, result.stderr)
                for option in missing:
                    self.assertIn(option, result.stderr)

    def test_valid_coordinator_create(self):
        result = self.guard(self.command)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_denial_distinguishes_missing_section(self):
        reasons = set()
        for title in SECTIONS:
            self.write_body([title])
            result = self.guard(self.command)
            self.assertEqual(result.returncode, 2, result.stderr)
            reasons.add(result.stderr)
        self.assertEqual(len(reasons), len(SECTIONS), reasons)

    def test_subordinate_roles_cannot_use_create_alias(self):
        command = self.command.replace("issue create", "issue new")
        for role in ("lead", "supervisor", "builder", "tester", "test_writer", "reviewer", "researcher"):
            for prefix in ("", "HERDR_TRACKS_ROLE=coordinator "):
                with self.subTest(role=role, prefix=prefix):
                    result = self.guard(prefix + command, role)
                    self.assertEqual(result.returncode, 2, result.stderr)

    def test_alternate_forms_still_checked(self):
        self.write_body(["驗收標準"])
        for form in ("gh issue new -R o/r --title t {}", "gh -R o/r issue create --title t {}",
                     "env X=1 gh issue create -R o/r --title t {}",
                     "bash -c 'gh issue create -R o/r --title t {}'"):
            for args, missing in (("--label bug " + self.file_arg, "驗收標準"),
                                  (self.file_arg, "--label"), ("--label bug", "--body-file")):
                with self.subTest(form=form, missing=missing):
                    result = self.guard(form.format(args))
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(missing, result.stderr)

    def test_body_rewritten_by_same_command_is_denied(self):
        body = shlex.quote(str(self.body))
        for command in (f"printf bad > {body} && {TOKEN}{self.command}", f"{self.command} > {body}"):
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 2, result.stderr)

    def test_body_in_changed_directory_is_checked(self):
        other = self.ws / "other"
        other.mkdir()
        (other / "issue.md").write_text("bad", encoding="utf-8")
        directory = shlex.quote(str(other))
        (self.ws / "issue.md").write_text(self.body.read_text(encoding="utf-8"), encoding="utf-8")
        create = f"{self.create} --label bug --body-file issue.md"
        for option in (f"-C {directory}", f"--chdir={directory}"):
            with self.subTest(option=option):
                result = self.guard(f"env {option} {create}")
                self.assertEqual(result.returncode, 2, result.stderr)

    def test_required_sections_follow_label(self):
        repair = ["Root cause", "最小範例"]
        for label, missing in (("enhancement", repair), ("research", repair + ["Test seams"])):
            with self.subTest(label=label):
                self.write_body(missing)
                result = self.guard(f"{self.create} --label {label} {self.file_arg}")
                self.assertEqual(result.returncode, 0, result.stderr)
