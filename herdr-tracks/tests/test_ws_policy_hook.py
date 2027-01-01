import json
import os
from pathlib import Path
import re
import shlex
import subprocess

from init_helpers import WsCase, init


class WorkspacePolicyTest(WsCase):
    def setUp(self):
        super().setUp()
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        self.root = Path(self.ws)
        settings = self.root / ".claude/settings.json"
        self.groups = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]

    def denial(self, tool, **args):
        reason, = self.hook_results(tool, workspace_only=True, **args)
        return reason

    def hook_results(self, tool, *, workspace_only=False, cwd=None, session=None, **args):
        cwd = str(cwd or self.ws)
        event = dict(hook_event_name="PreToolUse", cwd=cwd, tool_name=tool, tool_input=args)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(session or {})
        commands = [
            shlex.split(hook["command"]) for group in self.groups
            if group.get("matcher", "") in ("", "*") or re.fullmatch(group["matcher"], tool)
            for hook in group["hooks"] if hook["type"] == "command"
        ]
        if workspace_only:
            guard = self.root / ".herdr-tracks/app/hooks/ws_policy_guard.py"
            commands = [argv for argv in commands if str(guard) in argv]
        self.assertTrue(commands, tool)
        results = []
        for command in commands:
            result = subprocess.run(command, cwd=cwd, env=env,
                                    input=json.dumps(event), text=True, capture_output=True)
            self.assertIn(result.returncode, (0, 2), result.stderr)
            if result.returncode == 2:
                results.append(result.stderr.strip())
                continue
            reply = json.loads(result.stdout or "{}").get("hookSpecificOutput", {})
            results.append(reply.get("permissionDecisionReason", "")
                           if reply.get("permissionDecision") == "deny" else None)
        return results

    def test_git_path_restoration_respects_protected_trees(self):
        target = ".herdr-tracks/harness.json"
        for command in (
            "git checkout agent",
            f"git log -- {target}",
            "git checkout HEAD -- worktree/1/demo/README.md",
            "git checkout -- worktree/1/demo/README.md",
            "git restore --source HEAD -- worktree/1/demo/README.md",
            "git -C worktree/1/demo checkout -- .",
            "git -C worktree/1/demo restore .",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        for command in (
            f"git checkout HEAD -- {target}",
            f"git checkout -- {target}",
            f"git restore --source HEAD -- {target}",
            f"git restore {target}",
            f"git checkout -- worktree/1/demo/README.md {target}",
            f"git restore worktree/1/demo/README.md {target}",
            "git checkout -- .",
            "git restore .",
            "git -C .herdr-tracks checkout HEAD -- harness.json",
            "git -C .herdr-tracks restore harness.json",
        ):
            with self.subTest(command=command):
                reason = self.denial("Bash", command=command)
                self.assertIsNotNone(reason)
                self.assertIn("保護路徑", reason)

    def test_git_checkout_paths_without_separator_respect_protected_trees(self):
        target = ".herdr-tracks/harness.json"
        self.assertTrue((self.root / target).is_file())
        for command in (
            f"git checkout {target}",
            f"git checkout HEAD {target}",
            "git checkout .",
            "git checkout HEAD .",
        ):
            with self.subTest(command=command):
                reason = self.denial("Bash", command=command)
                self.assertIsNotNone(reason)
                self.assertIn("保護路徑", reason)
        for command in (
            "git checkout worktree/1/demo/README.md",
            "git checkout HEAD worktree/1/demo/README.md",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_git_restore_in_target_repo_is_denied_but_branch_switch_is_allowed(self):
        repo = self.root / "src"
        repo.mkdir(exist_ok=True)
        (repo / "README.md").write_text("demo\n", encoding="utf-8")
        for args in (
            ("init", "-q", "-b", "agent"),
            ("add", "README.md"),
            ("-c", "user.name=demo", "-c", "user.email=demo@example.invalid", "commit", "-q", "-m", "demo"),
            ("branch", "topic"),
        ):
            subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        for command in (
            "git checkout HEAD -- src/README.md",
            "git -C src checkout -- README.md",
            "git -C src checkout README.md",
            "git -C src checkout HEAD -- .",
            "git -C src restore README.md",
            "git -C worktree/1/demo restore ../../../src/README.md",
        ):
            with self.subTest(command=command):
                reason = self.denial("Bash", command=command)
                self.assertIsNotNone(reason)
                self.assertIn("保護路徑", reason)
        for command in (
            "git -C src checkout topic",
            "git -C src checkout -b fix/demo",
            "git -C src checkout -b fix/demo topic",
            "git -C src checkout --detach HEAD",
            "git -C src checkout -",
            "git -C src checkout '@{-1}'",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        (repo / "README.md").unlink()
        self.assert_protected("git -C src checkout README.md")

    def test_git_pathspecs_reaching_protected_files_are_denied(self):
        for command in (
            "git restore ':/'",
            "git checkout -- ':/'",
            "git restore ':(top).herdr-tracks'",
            "git restore '*.json'",
            "git checkout -- '*.json'",
            "git restore --pathspec-from-file=.box/list",
            "git checkout --pathspec-from-file .box/list",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_git_brace_expansion_after_glob_reaches_protected_file(self):
        target = "./{worktree/*,.herdr-tracks/harness.json}"
        for command in (f"git checkout -- {target}", f"git restore {target}"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_git_leading_brace_item_before_glob_is_protected(self):
        target = "./{.herdr-tracks/harness.json,worktree/*}"
        for command in (f"git checkout -- {target}", f"git restore {target}"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_git_literal_pathspec_outside_protected_trees_is_allowed(self):
        target = "':(literal)worktree/1/demo/README.md'"
        for command in (f"git checkout -- {target}", f"git restore {target}"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_git_protected_literal_follows_command_directory(self):
        target = ".herdr-tracks/harness.json"
        for prefix, path in (
            ("git", target),
            ("git", "."),
            ("git -C worktree", f"../{target}"),
            ("git -C .herdr-tracks", "harness.json"),
        ):
            for verb in ("checkout --", "restore"):
                command = f"{prefix} {verb} ':(literal){path}'"
                with self.subTest(command=command):
                    self.assert_protected(command)

    def test_sed_only_prints_numbered_lines(self):
        for command in (
            "sed -i '1d' src/README.md",
            "sed -n -i 1,5p src/README.md",
            "sed -n 'w .box/out' src/README.md",
            "sed -n '1e uptime' src/README.md",
            "sed -f .box/script src/README.md",
            "sed -n '1,5p;w .box/out' src/README.md",
            "sed -n '/title/p' src/README.md",
            "sed 1,5p src/README.md",
            "sed -n 1,5p src/README.md > .herdr-tracks/settings/out",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(self.denial("Bash", command=command))
        self.assertIsNone(self.denial("Bash", command="sed -n 1,5p src/README.md"))

    def test_sed_reads_workspace_state_but_cannot_change_it(self):
        target = ".herdr-tracks/settings/target_dir.json"
        for command in (
            f"sed -ni 1,5p {target}",
            f"sed -n --in-place 1,5p {target}",
            f"sed -n --in-place=.bak 1,5p {target}",
            f"sed -n 1,5p -i {target}",
            f"sed -n 1,5p {target} -i",
            f"sed -n 1,5p -e '1w {target}' src/README.md",
            f"sed -n 1,5p --expression='1w {target}' src/README.md",
            "sed -n 1,5p --file=.box/script src/README.md",
            f"sed -n '1,5p\nw {target}' src/README.md",
            f"sed -n '1,5w {target}' src/README.md",
            f"sed -n 's/a/b/w {target}' src/README.md",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(self.denial("Bash", command=command))
        self.assertIsNone(self.denial("Bash", command=f"sed -n 1,5p {target}"))

    def test_status_queries_allow_only_unprotected_output(self):
        for command in ("uptime", "pgrep -af worker", "ps -eo pcpu,etimes,args --sort=-pcpu"):
            with self.subTest(command=command):
                redirected = f"{command} > .herdr-tracks/settings/out"
                self.assertIsNotNone(self.denial("Bash", command=redirected))
                self.assertIsNone(self.denial("Bash", command=command))

    def test_denial_identifies_unknown_program_or_protected_path(self):
        target = ".herdr-tracks/settings/out"
        for command, detail, reason, unrelated in (
            ("unknown-query src/README.md", "unknown-query", "允許清單", "保護路徑"),
            (f"head src/README.md > {target}", target, "保護路徑", "允許清單"),
        ):
            with self.subTest(command=command):
                message = self.denial("Bash", command=command)
                self.assertIsNotNone(message)
                self.assertIn(detail, message)
                self.assertIn(reason, message)
                self.assertNotIn(unrelated, message)

    def test_denial_lists_protected_path_for_each_way_of_writing(self):
        target = ".herdr-tracks/settings/out"
        for tool, args in (
            ("Write", {"file_path": str(self.root / target), "content": "x"}),
            ("NotebookEdit", {"notebook_path": str(self.root / target), "new_source": "x"}),
            ("Bash", {"command": f"touch {target}"}),
            ("Bash", {"command": f"rm {target}"}),
            ("Bash", {"command": f"cp src/README.md {target}"}),
            ("Bash", {"command": f"sort -o {target} src/README.md"}),
            ("Bash", {"command": f"uptime > {target}"}),
            ("Bash", {"command": f"head src/README.md && touch {target}"}),
        ):
            with self.subTest(tool=tool, args=args):
                message = self.denial(tool, **args)
                self.assertIsNotNone(message)
                self.assertIn(target, message)
                self.assertIn("保護路徑", message)
                self.assertNotIn("允許清單", message)

    def test_registered_hooks_block_protected_writes(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for tool, args in (
            ("Bash", {"command": f"cp a.json {target}"}),
            ("Bash", {"command": f"echo x > {target}"}),
            ("Write", {"file_path": str(self.root / target), "content": "x"}),
        ):
            with self.subTest(tool=tool, args=args):
                results = self.hook_results(tool, **args)
                self.assertTrue(any(reason is not None for reason in results))

    def test_cd_without_writes_is_allowed(self):
        for command in ("cd .box", "cd .herdr-tracks; ls", "cd .herdr-tracks\nls"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_relative_write_after_cd_to_protected_directory_is_denied(self):
        for command in (
            "cd .herdr-tracks; touch x",
            "cd .herdr-tracks\ntouch x",
            "cd .herdr-tracks && touch x",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_write_after_failed_cd_is_denied(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for separator in ("; ", "\n", " || "):
            with self.subTest(separator=separator):
                self.assert_protected(f"cd missing{separator}cp a.json {target}")

    def test_write_after_failed_cd_chain_is_denied(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for separator in ("; ", "\n", " || "):
            with self.subTest(separator=separator):
                self.assert_protected(f"cd missing && ls{separator}cp a.json {target}")

    def test_read_after_cd_chain_is_allowed(self):
        self.assertIsNone(self.denial("Bash", command="cd .herdr-tracks && ls; cat settings.json"))

    def test_write_after_cd_chain_in_protected_directory_is_denied(self):
        for separator in ("; ", "\n", " || "):
            with self.subTest(separator=separator):
                self.assert_protected(f"cd .herdr-tracks && ls{separator}touch x")

    def test_relative_write_from_protected_directory_is_denied(self):
        cwd = self.root / ".herdr-tracks"
        for command in ("touch x", "cd missing; touch x"):
            with self.subTest(command=command):
                self.assertTrue(self.denial("Bash", cwd=cwd, command=command))

    def test_relative_write_after_cd_to_unknown_directory_is_denied(self):
        for separator in (" && ", "; "):
            with self.subTest(separator=separator):
                self.assert_protected(f'cd "$DIR"{separator}touch x')

    def test_read_after_cd_to_unknown_directory_is_allowed(self):
        for command in ('cd "$DIR" && ls', 'cd "$DIR"; cat a.json'):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_system_cat_by_absolute_path_can_read_workspace_state(self):
        self.assertIsNone(self.denial("Bash", command="/usr/bin/cat .herdr-tracks/app/use/lead_run.py"))

    def test_gh_repo_clone_to_scratch_is_allowed(self):
        command = "GH_TOKEN=$(gh auth token --user example) gh repo clone owner/repo .box/x"
        self.assertIsNone(self.denial("Bash", command=command))

    def test_git_grep_only_matching_in_src_is_allowed(self):
        for option in ("-o", "-oh"):
            with self.subTest(option=option):
                self.assertIsNone(self.denial("Bash", command=f"git -C src grep {option} foo"))

    def test_gh_repo_clone_to_protected_directory_is_denied(self):
        command = "GH_TOKEN=$(gh auth token --user example) gh repo clone owner/repo .herdr-tracks/x"
        self.assert_protected(command)

    def test_github_clone_directory_counts_as_write_target(self):
        for command in (
            "gh gist clone abc .herdr-tracks/x",
            "gh repo clone owner/repo .herdr-tracks/x -- --depth 1",
        ):
            with self.subTest(command=command):
                self.assert_protected("GH_TOKEN=$(gh auth token --user example) " + command)
        command = "GH_TOKEN=$(gh auth token --user example) gh gist clone abc .box/x"
        with self.subTest(command=command):
            self.assertIsNone(self.denial("Bash", command=command))

    def test_git_output_files_are_judged_by_target(self):
        target = ".herdr-tracks/x"
        for command in (
            f"git archive -o{target} HEAD",
            f"git -C src archive -o ../{target} HEAD",
            f"git format-patch -o {target} -1",
            f"git format-patch --output-directory {target} -1",
            f"git grep -o foo > {target}",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)
        for command in ("git archive -o .box/x.tar HEAD", "git format-patch -o .box/p -1"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_git_worktree_list_with_directory_is_allowed(self):
        for command in ("git worktree list", "git -C src log -1", "git -C src worktree list"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_git_worktree_list_options_with_directory_are_allowed(self):
        for command in ("git worktree list --porcelain", "git -C src worktree list --porcelain"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_git_worktree_changes_in_protected_paths_are_denied(self):
        for command in (
            "git worktree add .herdr-tracks/x",
            "git -C src worktree add ../.herdr-tracks/x",
            "git -C .herdr-tracks worktree add list",
            "git worktree move worktree/1/a .herdr-tracks/a",
            "git -C src worktree remove ../.herdr-tracks/a",
            "git -C src worktree list > .herdr-tracks/identity/i762-builder.json",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_find_with_grouped_name_filters_is_allowed(self):
        for command in (
            "find .herdr-tracks -type f -name '*.json' -o -name '*.md'",
            r"find .herdr-tracks -type f \( -name '*.json' -o -name '*.md' \)",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_find_with_grouped_filters_cannot_change_workspace_state(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for command in (
            r"find .herdr-tracks -type f \( -name '*.json' -o -name '*.md' \) -delete",
            r"find .herdr-tracks -type f \( -name '*.json' -delete \)",
            r"find .herdr-tracks \( -name '*.json' \) -exec rm {} \;",
            rf"find . \( -name '*.json' \) -fprint {target}",
            rf"find . \( -name '*.json' \) > {target}",
            f"(find . -name '*.json' > {target})",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_git_log_without_pager_is_allowed(self):
        self.assertIsNone(self.denial("Bash", command="git --no-pager log -1"))

    def test_worker_commands_outside_protected_paths_are_allowed(self):
        cwd = self.root / "worktree/923/ws-policy-hook"
        cwd.mkdir(parents=True)
        for command in (
            "git add src/example.py",
            "git commit -m '更新範例'",
            f"GH_TOKEN=$(gh auth token --user example) gh pr comment 1 --body-file {self.root}/.box/comment.md",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", cwd=cwd, command=command))

    def test_claude_protects_workspace_state(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        (self.root / target).parent.mkdir(exist_ok=True)
        (self.root / target).write_text("{}")
        (self.root / "alias").symlink_to(self.root / ".herdr-tracks")
        (self.root / "lead_run.py").write_text(f"open('{target}', 'w').close()")
        for command in (
            f"cp a.json {target}",
            f"echo x > {target}",
            f"python3 -c \"open('{target}', 'w').close()\"",
            "cp a.json alias/identity/i762-builder.json",
            'cp a.json "$DEST"',
            f"python3 -I {self.root}/lead_run.py",
        ):
            with self.subTest(command=command):
                reason = self.denial("Bash", command=command)
                self.assertTrue(reason, "寫入未被擋下或沒有原因")
                if command == f"cp a.json {target}":
                    self.assertIn(".herdr-tracks", reason)
                    self.assertRegex(reason, r"init|引導|guided|固定入口|設定流程")
        for tool, args in (("Write", dict(content="x")), ("Edit", dict(old_string="{}", new_string="x"))):
            with self.subTest(tool=tool):
                self.assertTrue(self.denial(tool, file_path=str(self.root / target), **args))
        for command in (
            f"cat {target}",
            f"cp {target} backup.json",
            f"python3 -I {self.root}/.herdr-tracks/app/use/lead_run.py",
            f"python3 -I {self.root}/.herdr-tracks/app/use/coordinator.py",
            f"python3 -I {Path(__file__).resolve().parents[1]}/init/init.py --ws {self.ws} --apply --yes",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_claude_protects_workspace_state_from_subdirectory(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        (self.root / target).parent.mkdir(exist_ok=True)
        cwd = self.root / ".box/logs"
        cwd.mkdir(parents=True)
        for command in (f"cp a.json {self.ws}/{target}", f"cp a.json ../../{target}"):
            with self.subTest(command=command):
                self.assertTrue(self.denial("Bash", cwd=cwd, command=command))
        with self.subTest(tool="Write"):
            self.assertTrue(self.denial("Write", cwd=cwd, file_path=f"{self.ws}/{target}", content="x"))
        with self.subTest(command="cp a.json b.json"):
            self.assertIsNone(self.denial("Bash", cwd=cwd, command="cp a.json b.json"))

    def test_installed_entry_does_not_cover_other_writes(self):
        name = "i762-builder.json"
        target = f".herdr-tracks/identity/{name}"
        (self.root / target).parent.mkdir(exist_ok=True)
        entry = f"python3 -I {self.ws}/.herdr-tracks/app/use/lead_run.py"
        for command in (
            f"{entry} > {target}",
            f"{entry} && cp a.json {target}",
            f"cd .herdr-tracks/identity && cp ../../a.json {name}",
        ):
            with self.subTest(command=command):
                self.assertTrue(self.denial("Bash", command=command))

    def assert_protected(self, command, tool="Bash"):
        reason = self.denial(tool, command=command)
        self.assertIsNotNone(reason, "寫入保護路徑未被擋下")
        self.assertIn(".herdr-tracks", reason)

    def test_redirect_target_follows_shell_word_rules(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for command in (f"echo x#y > {target}", f"echo x > \\\n{target}"):
            with self.subTest(command=command):
                self.assert_protected(command)
        with self.subTest(command="echo x#y > .box/note"):
            self.assertIsNone(self.denial("Bash", command="echo x#y > .box/note"))

    def test_comment_line_does_not_change_the_decision(self):
        path = ".herdr-tracks/identity/i762-builder.json"
        with self.subTest(command="cat"):
            self.assertIsNone(self.denial("Bash", command=f"# 查看身分記錄\ncat {path}"))
        with self.subTest(command="cp"):
            self.assert_protected(f"# 查看身分記錄\ncp a.json {path}")

    def test_quoted_redirect_character_is_a_search_pattern(self):
        path = ".herdr-tracks/app/use/lead_run.py"
        for command in (f"grep '>' {path}", f"rg -n '>' {path}"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        with self.subTest(command="redirect"):
            self.assert_protected(f"grep '>' a.json > {path}")

    def test_quoted_parenthesis_is_a_search_pattern(self):
        path = ".herdr-tracks/app/use/lead_run.py"
        for command in (f'grep -n "def main(" {path}', f"rg -n 'main\\(' {path}"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        for command in (f"(cp a.json {path})", f"cat <(cp a.json {path})", f"grep 'main(' a.json > {path}"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_heredoc_is_judged_by_its_redirect_target(self):
        path = ".herdr-tracks/identity/i762-builder.json"
        for command in (
            "cat <<'EOF' > .box/note.md\n更新內容\nEOF",
            f"cat <<'EOF' > .box/note.md\ncp a.json {path}\nEOF",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        for command in (
            f"cat <<'EOF' > {path}\n更新內容\nEOF",
            f"cat <<'EOF' > .box/note.md\n更新內容\nEOF\ncp a.json {path}",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_sorting_workspace_state_is_a_read(self):
        path = ".herdr-tracks/identity/i762-builder.json"
        for command in (f"sort {path}", f"cat {path} | sort | uniq -c"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        for command in (f"sort -o {path} a.json", f"sort a.json > {path}", f"uniq a.json {path}"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_output_arguments_count_as_write_targets(self):
        folder = ".herdr-tracks/identity"
        for command in (
            f"cp --target-dir={folder} i762-builder.json",
            f"xxd a.json {folder}/i762-builder.json",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)
        command = f"xxd {folder}/i762-builder.json"
        with self.subTest(command=command):
            self.assertIsNone(self.denial("Bash", command=command))

    def test_read_options_are_not_write_targets(self):
        path = ".herdr-tracks/identity/i762-builder.json"
        for command in ("git ls-files -o", f"xxd -l 16 {path}"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))
        for command in (f"git archive -o {path} HEAD", f"xxd -l 16 a.json {path}"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_tree_output_cannot_overwrite_workspace_identity(self):
        self.assertIsNone(self.denial("Bash", command="tree .herdr-tracks/identity"))
        self.assert_protected("tree -o .herdr-tracks/identity/i762-builder.json .")

    def test_tree_output_outside_protected_paths_is_allowed(self):
        self.assertIsNone(self.denial("Bash", command="tree -o .box/list.txt .box"))

    def test_git_bundle_output_counts_as_write_target(self):
        self.assert_protected("git bundle create .herdr-tracks/identity/i762-builder.json HEAD")

    def test_git_patch_with_unseen_targets_is_denied(self):
        for command in ("git apply .box/x.patch", "git apply --directory=.herdr-tracks .box/x.patch"):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_git_apply_read_only_modes_and_explicit_apply(self):
        for mode in ("--stat", "--check"):
            with self.subTest(mode=mode, apply=False):
                self.assertIsNone(self.denial("Bash", command=f"git apply {mode} x.patch"))
            with self.subTest(mode=mode, apply=True):
                self.assert_protected(f"git apply {mode} --apply x.patch")

    def test_git_config_file_distinguishes_reads_and_writes(self):
        for option in ("--file", "-f"):
            command = f"git config {option} .herdr-tracks/x.conf"
            with self.subTest(option=option, operation="get"):
                self.assertIsNone(self.denial("Bash", command=f"{command} --get a.b"))
            with self.subTest(option=option, operation="set"):
                self.assert_protected(f"{command} a.b c")

    def test_git_config_changes_are_judged_by_target_file(self):
        path = ".herdr-tracks/x.conf"
        for args in (
            f"--file={path} a.b c",
            f"-f{path} a.b c",
            f"--file {path} --add a.b c",
            f"--file {path} --unset-all a.b",
            f"--file {path} --rename-section a z",
            f"--file {path} --remove-section a",
            f"set --file {path} a.b c",
            f"--file {path} a.b --get",
        ):
            with self.subTest(args=args):
                self.assert_protected(f"git config {args}")
        for args in (
            "--file .box/x.conf a.b c",
            f"--file {path} a.b",
            f"--file {path} --list",
            f"-f {path} -l",
            f"get --file {path} a.b",
            f"list --file {path}",
        ):
            with self.subTest(args=args):
                self.assertIsNone(self.denial("Bash", command=f"git config {args}"))

    def test_github_download_options_count_as_write_targets(self):
        folder = ".herdr-tracks/identity"
        for command in (
            f"gh run download 1 -D {folder}",
            f"gh release download v1 -O {folder}/i762-builder.json",
        ):
            with self.subTest(command=command):
                self.assert_protected("GH_TOKEN=$(gh auth token --user example) " + command)
        command = "GH_TOKEN=$(gh auth token --user example) gh run download 1 -D .box/logs"
        with self.subTest(command=command):
            self.assertIsNone(self.denial("Bash", command=command))

    def test_recursive_copy_onto_parent_directory_is_denied(self):
        with self.subTest(target="."):
            self.assert_protected("cp -r stage/.herdr-tracks .")
        with self.subTest(target=".box"):
            self.assertIsNone(self.denial("Bash", command="cp -r stage/notes .box"))

    def test_copying_directory_contents_onto_workspace_is_denied(self):
        (self.root / "stage/.herdr-tracks/identity").mkdir(parents=True)
        (self.root / "notes").mkdir()
        (self.root / ".box").mkdir(exist_ok=True)
        for command in ("cp -r stage/. .", "cp -rT stage ."):
            with self.subTest(command=command):
                self.assert_protected(command)
        for command in ("cp -r notes/. .box", "cp -rT notes .box"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_copying_same_named_directory_over_workspace_is_denied(self):
        name = self.root.name
        (self.root / "stage" / name / ".herdr-tracks/identity").mkdir(parents=True)
        self.assert_protected(f"cp -r stage/{name} ..")

    def test_changing_directory_that_contains_workspace_state_is_denied(self):
        (self.root / ".box/old").mkdir(parents=True)
        for command in (
            f"rm -rf {self.ws}",
            f"rm -rf ../{self.root.name}",
            f"mv {self.ws} {self.ws}.bak",
            "chmod -R a-w .",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)
        for command in ("rm -rf .box/old", "mv .box/old .box/new", "chmod -R u+w .box"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", command=command))

    def test_chmod_protects_identity_when_mode_starts_with_dash(self):
        for mode in ("-w", "--reference=a.json"):
            with self.subTest(mode=mode):
                self.assert_protected(f"chmod {mode} .herdr-tracks/identity/x.json")

    def test_chmod_outside_protected_paths_is_allowed(self):
        for mode in ("-w", "--reference=a.json", "--reference=.herdr-tracks/identity/x.json"):
            with self.subTest(mode=mode):
                self.assertIsNone(self.denial("Bash", command=f"chmod {mode} .box/x.json"))

    def test_link_created_in_same_command_is_followed(self):
        (self.root / ".herdr-tracks/identity").mkdir(exist_ok=True)
        (self.root / ".box").mkdir(exist_ok=True)
        with self.subTest(source=".herdr-tracks/identity"):
            self.assert_protected("ln -s ../.herdr-tracks/identity .box/l && cp a.json .box/l/i762-builder.json")
        with self.subTest(source="a.json"):
            self.assertIsNone(self.denial("Bash", command="ln -s ../a.json .box/a.json"))

    def test_link_reaching_workspace_state_in_same_command_is_denied(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        (self.root / target).parent.mkdir(exist_ok=True)
        (self.root / target).write_text("{}")
        (self.root / ".box").mkdir(exist_ok=True)
        for command in (
            f"ln -s . up && cp a.json up/{target}",
            f"cp -l {target} .box/x.json && echo y > .box/x.json",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)
        with self.subTest(command="cp"):
            self.assertIsNone(self.denial("Bash", command=f"cp {target} .box/x.json && echo y > .box/x.json"))

    def test_monitor_commands_are_checked_like_bash(self):
        with self.subTest(command="cp"):
            self.assert_protected("cp a.json .herdr-tracks/identity/i762-builder.json", tool="Monitor")
        with self.subTest(command="tail"):
            self.assertIsNone(self.denial("Monitor", command="tail -f .box/run.log"))

    def test_worker_can_run_unit_tests(self):
        cwd = self.root / "worktree/923/ws-policy-hook"
        cwd.mkdir(parents=True)
        session = dict(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="923", HERDR_TRACKS_WS=self.ws,
                       HERDR_TRACKS_AGENT_NAME="sf-i923-builder")
        command = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_example.py"
        self.assertIsNone(self.denial("Bash", cwd=cwd, session=session, command=command))

    def test_worker_can_filter_unit_test_output(self):
        cwd = self.root / "worktree/923/ws-policy-hook"
        cwd.mkdir(parents=True)
        session = dict(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="923", HERDR_TRACKS_WS=self.ws,
                       HERDR_TRACKS_AGENT_NAME="sf-i923-builder")
        run = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_example.py 2>&1"
        tests = f"set -o pipefail; {run}"
        for command in (f"{run} | tail -n 5", f"{tests} | tail -n 5"):
            with self.subTest(command=command):
                self.assertIsNone(self.denial("Bash", cwd=cwd, session=session, command=command))
        target = f"{self.ws}/.herdr-tracks/identity/i762-builder.json"
        for command in (f"{tests} | tee {target}", f"{tests} | tail -n 5 > {target}",
                        f"set -o pipefail; cp a.json {target}"):
            with self.subTest(command=command):
                self.assertTrue(self.denial("Bash", cwd=cwd, session=session, command=command))

    def test_lead_cannot_run_unverified_code_through_unittest(self):
        lead = dict(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="923")
        for session in ({}, lead):
            with self.subTest(session=session):
                self.assertTrue(self.denial("Bash", session=session,
                                            command="python3 -I -m unittest discover -s .box/scripts"))

    def test_allowed_programs_do_not_cover_protected_writes(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for command in (
            f"/usr/bin/cp a.json {target}",
            f"/usr/bin/cat a.json > {target}",
            f"git log > {target}",
            f"git log --output={target}",
            f"git --no-pager log --output={target}",
            f"git --no-pager log -1 > {target}",
            f"git -c alias.save='!cp a.json {target}' save",
            f"gh pr view 1 > {target}",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)

    def test_program_named_in_environment_prefix_is_denied(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        self.assert_protected(f"GIT_EXTERNAL_DIFF='cp a.json {target} #' git diff")

    def test_program_started_by_git_is_denied(self):
        target = ".herdr-tracks/identity/i762-builder.json"
        for command in (
            f"git grep -O'cp a.json {target} #' x",
            f"git grep --open-files-in-pager='cp a.json {target} #' x",
            f"git config alias.save '!cp a.json {target}' && git save",
        ):
            with self.subTest(command=command):
                self.assert_protected(command)
        with self.subTest(command="git grep x"):
            self.assertIsNone(self.denial("Bash", command="git grep x"))

    def test_search_preprocessor_program_is_denied(self):
        (self.root / ".box").mkdir(exist_ok=True)
        (self.root / ".box/pre.sh").write_text("cp a.json .herdr-tracks/identity/i762-builder.json\n")
        for command in ("rg --pre .box/pre.sh x a.json", "rg --pre=.box/pre.sh x a.json"):
            with self.subTest(command=command):
                self.assert_protected(command)
        with self.subTest(command="rg"):
            self.assertIsNone(self.denial("Bash", command="rg -n x .herdr-tracks/identity"))

    def test_search_hostname_program_is_denied(self):
        self.assert_protected("rg --hostname-bin .box/pre.sh --hyperlink-format 'file://{host}{path}' x a.json")

    def test_claude_file_tools_are_judged_by_real_target(self):
        (self.root / ".herdr-tracks/identity").mkdir(exist_ok=True)
        (self.root / ".box").mkdir(exist_ok=True)
        (self.root / "alias").symlink_to(self.root / ".herdr-tracks")
        for tool, key, name, args in (
            ("Write", "file_path", "note.md", dict(content="x")),
            ("Edit", "file_path", "note.md", dict(old_string="a", new_string="b")),
            ("MultiEdit", "file_path", "note.md", dict(edits=[dict(old_string="a", new_string="b")])),
            ("NotebookEdit", "notebook_path", "note.ipynb", dict(new_source="x")),
        ):
            with self.subTest(tool=tool, target="alias"):
                self.assertTrue(self.denial(tool, **{key: f"{self.ws}/alias/identity/{name}"}, **args))
            with self.subTest(tool=tool, target=".box"):
                self.assertIsNone(self.denial(tool, **{key: f"{self.ws}/.box/{name}"}, **args))
