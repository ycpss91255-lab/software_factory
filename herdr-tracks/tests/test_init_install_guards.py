import io
import os
import shutil
from pathlib import Path
from unittest import mock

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

    def test_new_global_hook_or_skill_is_refused(self):
        for rel in ("hooks/new.py", "skills/new/SKILL.md"):
            with self.subTest(rel=rel):
                path = Path(self.home, ".claude", rel)
                path.parent.mkdir(parents=True, exist_ok=True)
                item = FakeItem("outside").item()
                item.apply = lambda ctx: path.write_bytes(b"new")
                plan = self.apply(item)
                self.assertFalse(path.exists())
                self.assertTrue(plan["failed"])

    def in_directory(self, folder, action):
        fd = os.open(folder, os.O_RDONLY)
        try:
            action(fd)
        finally:
            os.close(fd)

    def test_global_files_survive_relative_deletes(self):
        hook = Path(self.home, ".claude/hooks/custom.py")
        skill = Path(self.home, ".claude/skills/other/SKILL.md")
        deletes = {
            hook: lambda ctx: self.in_directory(hook.parent, lambda fd: os.unlink(hook.name, dir_fd=fd)),
            skill: lambda ctx: shutil.rmtree(skill.parent),
        }
        for path, delete in deletes.items():
            with self.subTest(path=path.name):
                path.parent.mkdir(parents=True)
                path.write_text("mine", encoding="utf-8")
                item = FakeItem("outside").item()
                item.apply = delete
                plan = self.apply(item)
                self.assertTrue(path.exists(), "global file deleted")
                self.assertTrue(plan["failed"])

    def test_global_config_directory_cannot_be_renamed(self):
        for folder in (".claude", ".codex", ".gemini"):
            with self.subTest(folder=folder):
                path = Path(self.home, folder)
                path.mkdir(exist_ok=True)
                target = Path(self.tmp, folder)
                item = FakeItem("outside").item()
                item.apply = lambda ctx: path.rename(target)
                plan = self.apply(item)
                self.assertTrue(path.is_dir())
                self.assertFalse(target.exists())
                self.assertTrue(plan["failed"])

    def test_global_hook_and_skill_links_cannot_write_outside_home(self):
        for rel, inner in (("hooks/custom.py", ""), ("skills/other", "SKILL.md")):
            with self.subTest(rel=rel):
                link = Path(self.home, ".claude", rel)
                link.parent.mkdir(parents=True)
                target = Path(self.tmp, link.name)
                real = target / inner
                real.parent.mkdir(parents=True, exist_ok=True)
                real.write_bytes(b"mine")
                link.symlink_to(target)
                item = FakeItem("outside").item()
                item.apply = lambda ctx: (link / inner).write_bytes(b"changed")
                plan = self.apply(item)
                self.assertEqual(real.read_bytes(), b"mine")
                self.assertTrue(plan["failed"])

    def assert_linked_skill_survives(self, name, change, folder=".claude"):
        real = Path(self.tmp, "external", name)
        real.mkdir(parents=True)
        (real / "SKILL.md").write_bytes(b"mine")
        link = Path(self.home, folder, "skills", name)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(real, target_is_directory=True)
        item = FakeItem(name).item()
        item.apply = lambda ctx: change(link / "SKILL.md")
        plan = self.apply(item)
        self.assertEqual({p.name: p.read_bytes() for p in real.iterdir()}, {"SKILL.md": b"mine"})
        self.assertTrue(plan["failed"])

    def test_linked_skill_file_cannot_be_deleted_or_replaced(self):
        source = Path(self.tmp, "staged.md")
        source.write_bytes(b"changed")
        changes = {"delete": os.unlink, "replace": lambda path: os.replace(source, path)}
        for name, change in changes.items():
            with self.subTest(change=name):
                self.assert_linked_skill_survives(name, change)

    def test_linked_skill_write_is_refused_from_every_route(self):
        linked = Path(self.ws, "linked")
        linked.symlink_to(Path(self.home, ".claude/skills"), target_is_directory=True)
        routes = {"codex": (lambda path: path, ".codex"), "gemini": (lambda path: path, ".gemini"),
                  "workspace": (lambda path: linked / path.parent.name / path.name, ".claude")}
        for name, (route, folder) in routes.items():
            with self.subTest(route=name):
                self.assert_linked_skill_survives(name, lambda path: route(path).write_bytes(b"changed"), folder)

    def test_linked_global_files_survive(self):
        dotfiles = Path(self.tmp, "dotfiles")
        (dotfiles / "skills").mkdir(parents=True)
        claude = Path(self.home, ".claude")
        claude.mkdir()
        for rel, inner in (("settings.json", ""), ("skills", "SKILL.md")):
            with self.subTest(rel=rel):
                real = dotfiles / rel / inner
                real.write_text("mine", encoding="utf-8")
                (claude / rel).symlink_to(dotfiles / rel)
                item = FakeItem("outside").item()
                item.apply = lambda ctx: (claude / rel / inner).write_bytes(b"changed")
                plan = self.apply(item)
                self.assertEqual(real.read_bytes(), b"mine")
                self.assertTrue(plan["failed"])

    def test_linked_config_directory_keeps_hooks_and_skills_protected(self):
        for folder in (".claude", ".codex", ".gemini"):
            external = Path(self.tmp, "external" + folder)
            external.mkdir()
            link = Path(self.home, folder)
            link.symlink_to(external, target_is_directory=True)
            for rel in ("hooks.json", "hooks/custom.py", "skills/other/SKILL.md"):
                with self.subTest(folder=folder, rel=rel):
                    real = external / rel
                    real.parent.mkdir(parents=True, exist_ok=True)
                    real.write_bytes(b"mine")
                    item = FakeItem("outside").item()
                    item.apply = lambda ctx: (link / rel).write_bytes(b"changed")
                    plan = self.apply(item)
                    self.assertEqual(real.read_bytes(), b"mine")
                    self.assertTrue(plan["failed"])
            with self.subTest(folder=folder, change="rename"):
                item = FakeItem("outside").item()
                item.apply = lambda ctx: link.rename(Path(self.tmp, "moved" + folder))
                plan = self.apply(item)
                self.assertTrue(link.is_symlink())
                self.assertTrue(plan["failed"])

    def test_global_hook_survives_write_through_workspace_link(self):
        hook = Path(self.home, ".claude/hooks/custom.py")
        hook.parent.mkdir(parents=True)
        hook.write_text("mine", encoding="utf-8")
        link = Path(self.ws, "linked")
        link.symlink_to(hook.parent, target_is_directory=True)
        item = FakeItem("outside").item()
        item.apply = lambda ctx: (link / hook.name).write_bytes(b"changed")
        plan = self.apply(item)
        self.assertEqual(hook.read_bytes(), b"mine")
        self.assertTrue(plan["failed"])

    def test_direct_workspace_write_fails(self):
        item = FakeItem("direct").item()

        def write(ctx):
            path = Path(ctx.ws, ".herdr-tracks", "direct.txt")
            path.parent.mkdir(exist_ok=True)
            with path.open("w", encoding="utf-8") as stream:
                stream.write("direct")

        item.apply = write
        self.assertTrue(self.apply(item)["failed"])

    def test_replacing_workspace_file_directly_fails(self):
        path = Path(self.ws, ".herdr-tracks", "kept.txt")
        path.parent.mkdir()
        path.write_text("old", encoding="utf-8")
        source = Path(self.tmp, "staged.txt")
        source.write_text("new", encoding="utf-8")
        item = init.Item("replace", 1,
                         lambda ctx: init.Status("done" if path.read_text(encoding="utf-8") == "new" else "missing"),
                         "Install?", lambda ctx: os.replace(source, path))
        self.assertTrue(self.apply(item)["failed"])

    def test_relative_workspace_changes_fail(self):
        folder = Path(self.ws, "data")
        folder.mkdir()
        kept = folder / "kept.txt"
        kept.write_text("old", encoding="utf-8")
        flags = os.O_WRONLY | os.O_CREAT
        changes = {
            "delete": lambda fd: os.unlink(kept.name, dir_fd=fd),
            "create": lambda fd: os.close(os.open("new.txt", flags, dir_fd=fd)),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                item = FakeItem("relative").item()
                item.apply = lambda ctx: self.in_directory(folder, change)
                self.assertTrue(self.apply(item)["failed"])
                self.assertEqual([p.name for p in folder.iterdir()], [kept.name])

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

    def test_target_codex_hook_warning(self):
        import json

        command = f"python3 -I {self.ws}/.herdr-tracks/app/hooks/gh_explicit_account.py --codex"
        group = {"matcher": "Bash", "hooks": [{"type": "command", "command": command, "timeout": 30}]}
        self.check_warning(".codex/hooks.json", json.dumps({"hooks": {"PreToolUse": [group]}}))

    def test_target_agy_hook_warning(self):
        import json

        command = f"python3 -I {self.ws}/.herdr-tracks/app/hooks/gh_explicit_account.py --agy"
        group = {"matcher": "run_command", "hooks": [{"type": "command", "command": command, "timeout": 30}]}
        self.check_warning(".agents/hooks.json", json.dumps({"herdr-tracks": {"PreToolUse": [group]}}))

    def test_target_template_warning(self):
        source = Path(__file__).resolve().parents[2] / "skills/tdd-workflow-init/templates/github"
        name = "pull_request_template.md"
        self.check_warning(".github/" + name, (source / name).read_text(encoding="utf-8"))

    def test_target_issue_form_warning(self):
        source = Path(__file__).resolve().parents[2] / "skills/tdd-workflow-init/templates/github"
        name = "ISSUE_TEMPLATE/01-feature.yml"
        self.check_warning(".github/" + name, (source / name).read_text(encoding="utf-8"))

    def model_effort_prompts(self):
        output, prompts = io.StringIO(), []

        class Terminal(io.StringIO):
            seen = 0

            def isatty(self):
                return True

            def readline(self, *args):
                text = output.getvalue()
                prompts.append(text[self.seen:].lower())
                self.seen = len(text)
                return super().readline(*args)

        init.interact_all(self.ws, Terminal("\n" * 20), output, home=self.home, env={})
        self.assertTrue(prompts)
        return [text for text in prompts if "effort" in text.strip().splitlines()[-1]]

    def test_unspecified_model_effort_prompts_with_advice(self):
        config = Path(self.tmp, "config.toml")
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_CONFIG": str(config)}):
            config.write_text('[init]\nlang = "en"\n[agents.review]\nmodel = "opus"\n', encoding="utf-8")
            self.assertEqual(self.model_effort_prompts(), [])
            config.write_text('[init]\nlang = "en"\n', encoding="utf-8")
            prompts = self.model_effort_prompts()
        self.assertTrue(prompts, "model/effort prompt missing")
        self.assertRegex(prompts[0].strip().splitlines()[-1], r"model.*[?？]")
        self.assertRegex(prompts[0], "recommend|suggest|建議")
        self.assertRegex(prompts[0], r"\bhigh\b(?![ -]risk)")
