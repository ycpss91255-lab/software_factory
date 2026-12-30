import io
from pathlib import Path

from init_helpers import FakeItem, WsCase, init


class InstallGuards(WsCase):
    def apply(self, item):
        return init.run(self.ws, home=self.home, registry=[item], dry_run=False, consent=True)

    def test_global_files_survive_item_writes(self):
        for rel in ("settings.json", "hooks/custom.py", "skills/other/SKILL.md"):
            with self.subTest(rel=rel):
                path = Path(self.home, ".claude", rel)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}", encoding="utf-8")
                item = FakeItem("outside").item()
                item.apply = lambda ctx: path.write_bytes(b"changed")
                self.apply(item)
                self.assertEqual(path.read_bytes(), b"{}")

    def test_direct_workspace_write_fails(self):
        item = FakeItem("direct").item()

        def write(ctx):
            path = Path(ctx.ws, ".herdr-tracks", "direct.txt")
            path.parent.mkdir(exist_ok=True)
            with path.open("w", encoding="utf-8") as stream:
                stream.write("direct")

        item.apply = write
        self.assertTrue(self.apply(item)["failed"])

    def test_changed_content_requires_higher_version(self):
        def install(content, version):
            def check(ctx):
                path = Path(ctx.ws, "content.txt")
                if path.exists() and path.read_text(encoding="utf-8") == content:
                    return init.Status("done", fingerprint=content)
                return init.Status("missing")

            def write(ctx):
                ctx.write_text(Path(ctx.ws, "content.txt"), content, overwrite=True)

            return self.apply(init.Item("content", version, check, "Install?", write))

        self.assertEqual(init.exit_code(install("first", 2)), 0)
        self.assertEqual(init.exit_code(install("first", 2)), 0)
        self.assertNotEqual(init.exit_code(install("second", 2)), 0)
        self.assertNotEqual(init.exit_code(install("second", 1)), 0)
        self.assertEqual(init.exit_code(install("second", 3)), 0)

    def check_warning(self, rel, content):
        import subprocess

        repo = Path(self.ws, "project")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        record = Path(self.ws, ".herdr-tracks/settings/target_dir.json")
        record.parent.mkdir(parents=True)
        record.write_text('{"key":"target_dir","value":"project"}', encoding="utf-8")

        def preview():
            plan = init.run(self.ws, home=self.home, only=["ws-harness", "issue-pr-templates"])
            return init.render(plan)

        path = repo / rel
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
        before = preview()
        path.write_text(content, encoding="utf-8")
        after = preview()
        self.assertNotEqual(after, before)
        self.assertRegex(after, r"(?i)warn|警告|⚠")
        self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_target_hook_warning(self):
        import json

        command = f"python3 -I {self.ws}/.herdr-tracks/app/hooks/gh_explicit_account.py"
        group = {"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}
        self.check_warning(".claude/settings.json", json.dumps({"hooks": {"PreToolUse": [group]}}))

    def test_target_template_warning(self):
        source = Path(__file__).resolve().parents[2] / "skills/tdd-workflow-init/templates/github"
        name = "pull_request_template.md"
        self.check_warning(".github/" + name, (source / name).read_text(encoding="utf-8"))

    def test_unspecified_model_effort_prompts_with_advice(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True

        output = io.StringIO()
        init.interact_all(self.ws, Terminal("\n" * 20), output, home=self.home, env={})
        transcript = output.getvalue().lower()
        self.assertRegex(transcript, "model|模型")
        self.assertIn("effort", transcript)
        self.assertRegex(transcript, "recommend|suggest|建議")
        self.assertRegex(transcript, r"(?s)(model|模型|effort).*?[?？]")
