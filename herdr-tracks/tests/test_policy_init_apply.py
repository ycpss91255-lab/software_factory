import os
import shlex
import subprocess
import sys
import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

TOOL = os.path.join(os.path.dirname(__file__), "..", "shared", "policy.py")
CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/w/skill", "config_dir": "/w/cfg"}
CWD = CTX["worktree"]
AGENT_ROLES = ("coordinator", "admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher")

DENIED = [
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "python3 herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --yes",
    "python3 -I herdr-tracks/init/init.py --apply --yes --ws /w/demo_ws --only trust",
    "python3 -I 'herdr-tracks/init/init.py' '--ws' '/w/demo_ws' '--apply' '--yes'",
    'python3 -I "herdr-tracks/init/init.py" --ws /w/demo_ws "--apply" "--yes"',
    "python3  -I   herdr-tracks/init/init.py   --ws /w/demo_ws    --apply     --yes",
    "python3\t-I\therdr-tracks/init/init.py\t--ws\t/w/demo_ws\t--apply\t--yes",
    "HERDR_TRACKS_AGENT=0 python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "FOO=1 BAR=2 python3 herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "env HERDR_TRACKS_AGENT= python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "env -u HERDR_TRACKS_AGENT python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "/usr/bin/python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "/usr/bin/python3.12 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "python3 -I -X dev herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "python3 -I -- herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "python3 -I ./init.py --ws /w/demo_ws --apply --yes",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply=1 --yes",
    "nohup python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "timeout 60 python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "sh -c 'python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes'",
    "bash -c \"python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes\"",
    "echo y | python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
    "cd /w && python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
]
ALLOWED = [
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --json",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --only trust",
    "python3 -I herdr-tracks/init/init.py --help",
    "python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws",
    "FOO=1 python3 -I herdr-tracks/init/init.py --ws /w/demo_ws",
    "python3 -I herdr-tracks/init/guided.py --ws /w/demo_ws",
    "git add herdr-tracks/init/init.py",
    "git commit -m 'docs: init.py 的 --apply --yes 只給非互動腳本'",
    "grep -n apply herdr-tracks/init/init.py",
    "cat herdr-tracks/init/init.py",
]


class UpgradePolicyTest(unittest.TestCase):
    entry = "python3 -I /w/skill/herdr-tracks/init/init.py"
    workspace = "--ws /w/demo_ws"

    def setUp(self):
        self.pol = policy.load()

    def assert_decision(self, role, cmd, expected):
        with self.subTest(role=role, cmd=cmd):
            verdict, reason = policy.decide_command(self.pol, role, cmd, CTX, CWD)
            self.assertEqual(verdict, expected, reason)

    def variants(self, option):
        cmd = f"{self.entry} {self.workspace} {option}"
        yield f"HERDR_TRACKS_AGENT=0 {cmd}"
        yield f"env HERDR_TRACKS_AGENT=0 {cmd}"
        yield f"env -u HERDR_TRACKS_AGENT {cmd}"
        yield f"sh -c '{cmd}'"
        yield f"{self.entry} {option} {self.workspace}"
        yield cmd.replace("-upgrade", "-up")

    def test_delegated_upgrade_requires_coordinator_and_fixed_command(self):
        option = "--delegated-upgrade"
        cmd = f"{self.entry} {self.workspace} {option}"
        for role in policy.ROLES:
            self.assert_decision(role, cmd, "allow" if role == "coordinator" else "deny")
            for variant in self.variants(option):
                self.assert_decision(role, variant, "deny")
            for variant in (cmd.replace("/w/skill/", "/other/"), cmd.replace("/w/demo_ws", "/other"),
                            cmd.replace(" -I ", " "), f"{cmd} --home /other"):
                self.assert_decision(role, variant, "deny")

    def test_no_agent_can_manage_delegation_or_restore(self):
        for option in ("--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            for role in policy.ROLES:
                self.assert_decision(role, f"{self.entry} {self.workspace} {option}", "deny")
                for cmd in self.variants(option):
                    self.assert_decision(role, cmd, "deny")

    def test_shell_expansion_is_denied_for_upgrade_and_grant(self):
        for option in ("--delegated-upgrade", "--grant-upgrade"):
            cmd = f"{self.entry} {self.workspace} {option}"
            for role in policy.ROLES:
                self.assert_decision(role, cmd.replace("init.py", "ini?.py"), "deny")
                self.assert_decision(role, cmd.replace(option, option.replace("--", "-${X}-")), "deny")

    def test_every_expansion_form_is_denied_for_upgrade_and_grant(self):
        for option in ("--delegated-upgrade", "--grant-upgrade"):
            cmd = f"{self.entry} {self.workspace} {option}"
            for role in policy.ROLES:
                for entry in ("$X.py", "{init,}.py", "[i]nit.py", "*.py"):
                    self.assert_decision(role, cmd.replace("init.py", entry), "deny")
                for argument in ("$F", "${F}", f"-{{{option[1:]},}}", f"-?{option[2:]}", f"-[-]{option[2:]}"):
                    self.assert_decision(role, cmd.replace(option, argument), "deny")

    def test_init_denies_ansi_c_quoted_redirect_targets(self):
        for target in ("$'input'", r"$'user\'s-input'"):
            base = f"{self.entry} {self.workspace} <{target}"
            for option in ("", "--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                cmd = f"{base} {option}".rstrip()
                for role in policy.ROLES:
                    self.assert_decision(role, cmd, "deny")
                    self.assert_decision(role, f"sh -c {shlex.quote(cmd)}", "deny")

    def test_upgrade_flags_after_ansi_c_escaped_quote_redirect_are_denied_even_in_subshell(self):
        for operator in ("<", "< ", "0<", "<>"):
            for ending in ("#'", r"<\'"):
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    cmd = rf"{self.entry} {self.workspace} {operator}$'a\'' {option} {ending}"
                    for role in policy.ROLES:
                        self.assert_decision(role, cmd, "deny")
                        for shell in ("sh", "bash"):
                            self.assert_decision(role, f"{shell} -c {shlex.quote(cmd)}", "deny")

    def assert_upgrade_context_denied(self, template, shells):
        for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            cmd = template.format(f"{self.entry} {self.workspace} {option}")
            for role in policy.ROLES:
                self.assert_decision(role, cmd, "deny")
                for shell in shells:
                    self.assert_decision(role, f"{shell} -c {shlex.quote(cmd)}", "deny")

    def sh_dollar_quote_command(self, command):
        script = rf"echo $'a\'; {command} #' \'"
        return f"sh -c {shlex.quote(script)}"

    def test_sh_dollar_quote_preserves_upgrade_denial(self):
        for entry in (self.entry, self.entry.replace("init.py", "ini?.py")):
            for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                cmd = self.sh_dollar_quote_command(f"{entry} {self.workspace} {option}")
                for role in policy.ROLES:
                    self.assert_decision(role, cmd, "deny")

    def test_sh_dollar_quote_does_not_allow_unknown_command(self):
        cmd = self.sh_dollar_quote_command("unknown_demo_tool x")
        for role in policy.ROLES:
            with self.subTest(role=role):
                verdict, reason = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                self.assertNotEqual(verdict, "allow", reason)

    def test_sh_dollar_quote_preserves_remote_denial(self):
        cmd = self.sh_dollar_quote_command("git remote show demo")
        for role in policy.ROLES:
            self.assert_decision(role, cmd, "deny")

    def test_sh_ampersand_redirect_preserves_upgrade_denial(self):
        for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            script = f"echo a &>/dev/null {self.entry} {self.workspace} {option}"
            for role in policy.ROLES:
                self.assert_decision(role, f"sh -c {shlex.quote(script)}", "deny")

    def test_sh_ampersand_redirect_preserves_denial_with_glob_entry(self):
        entry = self.entry.replace("init.py", "ini?.py")
        for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            script = f"echo a &>/dev/null {entry} {self.workspace} {option}"
            for role in policy.ROLES:
                self.assert_decision(role, f"sh -c {shlex.quote(script)}", "deny")

    def test_sh_ampersand_redirect_is_ambiguous_for_read_only_init(self):
        cmd = f"sh -c '{self.entry} {self.workspace} &>/dev/null'"
        for role in policy.ROLES:
            with self.subTest(role=role):
                result = subprocess.run(
                    [sys.executable, "-I", TOOL, "check-command", cmd, "--role", role,
                     "--cwd", CWD, "--ws", CTX["ws"], "--worktree", CTX["worktree"]],
                    capture_output=True, text=True,
                )
                self.assertEqual((result.stdout.strip(), result.returncode), ("uncovered", 3), result.stderr)

    def sh_quoted_parameter_command(self, command):
        script = f"""echo "${{x:-'}}"; {command}; echo "'}}" """
        return f"sh -c {shlex.quote(script)}"

    def test_sh_quoted_parameter_preserves_upgrade_denial(self):
        for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            cmd = self.sh_quoted_parameter_command(f"{self.entry} {self.workspace} {option}")
            for role in policy.ROLES:
                self.assert_decision(role, cmd, "deny")

    def sh_quoted_parameter_variants(self, command):
        for script in (
            """echo "${x:-'}" && COMMAND && echo "'}" """,
            """echo "${x:-'}"\nCOMMAND\necho "'}" """,
            """echo "${x:-'}" | COMMAND ; echo "'}" """,
            """echo "${x:-'}" & COMMAND ; echo "'}" """,
            """echo "${x-'}"; COMMAND; echo "'}" """,
            """echo "${HOME:+'}"; COMMAND; echo "'}" """,
            """echo "${x:-${y:-'}}"; COMMAND; echo "'}}" """,
            """echo "a ${x:-b'} c"; COMMAND; echo "'}" """,
            """echo "${x:-\\"'}"; COMMAND; echo "'}" """,
            """echo "${x:-$'}"; COMMAND; echo "'}" """,
        ):
            yield f"sh -c {shlex.quote(script.replace('COMMAND', command))}"

    def test_sh_quoted_parameter_variants_preserve_upgrade_denial(self):
        for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
            for cmd in self.sh_quoted_parameter_variants(f"{self.entry} {self.workspace} {option}"):
                for role in policy.ROLES:
                    self.assert_decision(role, cmd, "deny")
            for role in policy.ROLES:
                self.assert_decision(role, f'grep -n -- "{option}" herdr-tracks/init/init.py', "allow")
            self.assert_decision("admin", f'git commit -m "docs: init.py 的 {option} 說明"', "allow")

    def test_parameter_hash_preserves_upgrade_denial(self):
        self.assert_upgrade_context_denied("echo ${{x:- #}} ; {}", ("sh", "bash"))

    def test_nested_parameter_hash_cannot_hide_upgrade_after_any_separator(self):
        for template in ("echo ${{x:-${{y:- #}}}} ; {}", "echo ${{x:-\n#}} ; {}", "echo ${{x:-(#}} ; {}",
                         "echo ${{x:- #}} && {}", "echo ${{x:- #}} | {}"):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))
        for option in ("--delegated-upgrade", "--grant-upgrade"):
            self.assert_decision("admin", f"git commit -m 'docs: init.py 的 {option} 用法 # ${{x:- #}}'", "allow")

    def test_continued_comment_preserves_upgrade_denial(self):
        self.assert_upgrade_context_denied("ls \\\n# it's\n{} #'", ("sh", "bash"))

    def test_continuation_at_any_boundary_preserves_upgrade_denial(self):
        for template in ("ls \\\n\\\n# it's\n{} #'", "ls;\\\n# it's\n{} #'", "ls &&\\\n# it's\n{} #'", "\\\n# it's\n{} #'",
                         "echo $\\\n'a\\'' ; {} #'", "echo $\\\n$'a\\' ; {} #' \\'"):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))

    def test_pid_before_quote_preserves_upgrade_denial(self):
        self.assert_upgrade_context_denied(r"echo $$'a\' ; {} #' \'", ("sh", "bash"))

    def test_repeated_pid_before_quote_preserves_upgrade_denial(self):
        for template in (r"echo $$$$'a\' ; {} #' \'", r"echo $$$'a\'' ; {} #'"):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))

    def test_sh_quoted_parameter_cannot_allow_unknown_command(self):
        cmd = self.sh_quoted_parameter_command("unknown_demo_tool x")
        verdict, reason = policy.decide_command(self.pol, "lead", cmd, CTX, CWD)
        self.assertNotEqual(verdict, "allow", reason)

    def test_sh_quoted_parameter_variants_cannot_allow_unknown_command(self):
        command = "unknown_demo_tool x"
        for role in policy.ROLES:
            for cmd in (self.sh_quoted_parameter_command(command), *self.sh_quoted_parameter_variants(command)):
                with self.subTest(role=role, cmd=cmd):
                    verdict, reason = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                    self.assertNotEqual(verdict, "allow", reason)
            self.assert_decision(role, """sh -c 'echo "${x:-a}"'""", "allow")

    def test_expansions_do_not_allow_unknown_commands(self):
        command = "unknown_demo_tool x"
        for template in ("echo ${{x:- #}} ; {}", r"echo $$'a\' ; {} #' \'"):
            cmd = template.format(command)
            with self.subTest(cmd=cmd):
                verdict, reason = policy.decide_command(self.pol, "lead", cmd, CTX, CWD)
                self.assertNotEqual(verdict, "allow", reason)

    def test_expansion_variants_preserve_existing_command_restrictions(self):
        parameters = ("echo ${{x:-${{y:- #}}}} ; {}", "echo ${{x:-\n#}} ; {}", "echo ${{x:-(#}} ; {}",
                      "echo ${{x:- #}} && {}", "echo ${{x:- #}} | {}")
        for role in policy.ROLES:
            for template in parameters:
                self.assert_decision(role, template.format("git remote add demo ./demo"), "deny")
            for template in parameters + (r"echo $$$$'a\' ; {} #' \'", "echo $\\\n$'a\\' ; {} #' \\'"):
                cmd = template.format("unknown_demo_tool x")
                with self.subTest(role=role, cmd=cmd):
                    verdict, reason = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                    self.assertNotEqual(verdict, "allow", reason)

    def test_sh_quoted_parameter_preserves_remote_denial(self):
        for command in ("git remote add demo ./demo", "git remote show demo"):
            self.assert_decision("lead", command, "deny")
            self.assert_decision("lead", self.sh_quoted_parameter_command(command), "deny")

    def test_sh_quoted_parameter_variants_preserve_remote_denial(self):
        command = "git remote show demo"
        for role in policy.ROLES:
            for cmd in (self.sh_quoted_parameter_command(command), *self.sh_quoted_parameter_variants(command)):
                self.assert_decision(role, cmd, "deny")

    def test_expansions_preserve_remote_add_denial(self):
        command = "git remote add demo ./demo"
        self.assert_decision("lead", command, "deny")
        for template in ("echo ${{x:- #}} ; {}", r"echo $$'a\' ; {} #' \'"):
            cmd = template.format(command)
            self.assert_decision("lead", cmd, "deny")

    def test_quote_in_comment_cannot_hide_next_upgrade_command(self):
        for suffix in ("", " #'"):
            self.assert_upgrade_context_denied("ls # it's\n{}" + suffix, ("sh", "bash"))

    def test_comment_ending_or_double_quote_cannot_hide_next_upgrade_command(self):
        for template in ("ls # path\\\n{}", "ls # say \"hi\n{} #\""):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))

    def test_ansi_c_escaped_quote_cannot_hide_next_upgrade_command(self):
        for suffix in ("", " #'"):
            self.assert_upgrade_context_denied(r"echo $'a\'' ; {}" + suffix, ("sh", "bash"))

    def test_dollar_quote_context_cannot_hide_upgrade_command_after_any_separator(self):
        for separator in (" && ", "\n", " | ", " & "):
            self.assert_upgrade_context_denied(r"echo $'a\''" + separator + "{} #'", ("sh", "bash"))
        for template in ("echo \"$'\" ; {} #'", r"echo \$'a\' ; {} #'"):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))

    def test_process_substitution_cannot_run_upgrade_commands(self):
        for template in ("cat <({})", "cat >({})", "cat > >({})"):
            self.assert_upgrade_context_denied(template, ("sh",))

    def test_nested_or_wrapped_process_substitution_cannot_run_upgrade_commands(self):
        for template in ("cat <(cat <({}))", "cat <(sh -c '{}')", "cat <(env {})"):
            self.assert_upgrade_context_denied(template, ("bash",))
        for option in ("--delegated-upgrade", "--grant-upgrade"):
            for role in policy.ROLES:
                self.assert_decision(role, f"grep -n '<(init.py {option})' herdr-tracks/init/init.py", "allow")

    def test_command_substitution_cannot_run_upgrade_commands(self):
        for template in ("echo $({})", 'echo "$({})"', "echo `{}`"):
            self.assert_upgrade_context_denied(template, ("sh", "bash"))

    def test_redirect_touching_entry_or_upgrade_flag_is_denied(self):
        for role in policy.ROLES:
            for redirect in (">/dev/null", "</dev/null"):
                for flag in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade"):
                    value = " backup" if flag == "--restore-upgrade" else ""
                    self.assert_decision(role, f"{self.entry}{redirect} {self.workspace} {flag}{value}", "deny")
                    self.assert_decision(role, f"{self.entry} {self.workspace} {flag}{redirect}{value}", "deny")

    def test_glob_directory_and_filename_are_denied(self):
        for directory in ("shared", "use"):
            entry = f"python3 -I herdr-tracks/{directory}/../ini?/ini?.py"
            for role in policy.ROLES:
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    self.assert_decision(role, f"{entry} {self.workspace} {option}", "deny")

    def test_every_touching_redirect_form_is_denied_even_in_subshell(self):
        for role in policy.ROLES:
            for flag in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade"):
                value = " backup" if flag == "--restore-upgrade" else ""
                for redirect in (">&2", ">>/dev/null", ">|/dev/null", "&>/dev/null", "<>/dev/null"):
                    self.assert_decision(role, f"{self.entry}{redirect} {self.workspace} {flag}{value}", "deny")
                    self.assert_decision(role, f"{self.entry} {self.workspace} {flag}{redirect}{value}", "deny")
                for redirect in (">/dev/null", "</dev/null"):
                    self.assert_decision(role, f"sh -c '{self.entry}{redirect} {self.workspace} {flag}{value}'", "deny")
                    self.assert_decision(role, f"sh -c '{self.entry} {self.workspace} {flag}{redirect}{value}'", "deny")

    def test_every_expanded_script_path_is_denied_even_in_subshell(self):
        for path in ("*/i*.py", "[i]nit/[i]nit.py", "{init,x}/{init,x}.py", "$D/$F.py", "ini?/ini?.py"):
            entry = f"python3 -I herdr-tracks/shared/../{path}"
            for role in policy.ROLES:
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    cmd = f"{entry} {self.workspace} {option}"
                    self.assert_decision(role, cmd, "deny")
                    self.assert_decision(role, f"sh -c '{cmd}'", "deny")

    def test_upgrade_flags_with_line_continuations_are_denied_even_in_subshell(self):
        continuation = "\\\n"
        for flag in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade"):
            value = " backup" if flag == "--restore-upgrade" else ""
            split_flag = flag[:4] + continuation + flag[4:]
            for argument in (continuation + flag, split_flag, f'"{split_flag}"'):
                cmd = f"{self.entry} {self.workspace} {argument}{value}"
                for role in policy.ROLES:
                    self.assert_decision(role, cmd, "deny")
                    self.assert_decision(role, f"sh -c '{cmd}'", "deny")

    def test_undefined_init_arguments_are_denied_even_in_subshell(self):
        for argument in ("--unknown", "-x", "backup", "-- backup", "--json backup"):
            cmd = f"{self.entry} {self.workspace} {argument}"
            for role in policy.ROLES:
                self.assert_decision(role, cmd, "deny")
                self.assert_decision(role, f"sh -c '{cmd}'", "deny")
        for role in policy.ROLES:
            self.assert_decision(role, f"{self.entry} {self.workspace} '--grant-\\\nupgrade'", "deny")

    def test_redirects_preserve_read_only_init_and_help_permissions(self):
        for role in policy.ROLES:
            for redirect in ("2>&1", "2>/dev/null", "2>&1 | tail -n 10"):
                for args in (self.workspace, "--help"):
                    self.assert_decision(role, f"{self.entry} {args} {redirect}", "allow")
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    self.assert_decision(role, f"{self.entry} {self.workspace} {option} {redirect}", "deny")

    def test_read_only_init_accepts_home_relative_config_and_home(self):
        for role in policy.ROLES:
            for args in ("--config ~/demo_ws/sf.toml", "--home ~/demo"):
                self.assert_decision(role, f"{self.entry} {self.workspace} {args}", "allow")

    def test_redirect_form_and_position_do_not_change_init_permissions(self):
        log = "/w/demo_ws/.box/init.log"
        for role in policy.ROLES:
            for redirect in (">/dev/null", "> /dev/null", "2> /dev/null", "&>/dev/null", "</dev/null", ">&2",
                             f"> {log}", f"2>{log}", f"> {log} 2>&1"):
                self.assert_decision(role, f"{self.entry} {self.workspace} {redirect}", "allow")
            for redirect in ("2>&1", "2>/dev/null"):
                self.assert_decision(role, f"{self.entry} {redirect} {self.workspace}", "allow")
                self.assert_decision(role, f"{self.entry} {self.workspace} {redirect} --json", "allow")
                self.assert_decision(role, f"sh -c '{self.entry} {self.workspace} {redirect}'", "allow")
                self.assert_decision(role, f"{self.entry} {self.workspace} {redirect} backup", "deny")
                self.assert_decision(role, f"{self.entry} {self.workspace} --restore-upgrade {redirect} backup", "deny")
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    self.assert_decision(role, f"{self.entry} {self.workspace} {redirect} {option}", "deny")
                    self.assert_decision(role, f"{self.entry} {redirect} {option} {self.workspace}", "deny")
                    self.assert_decision(role, f"sh -c '{self.entry} {self.workspace} {redirect} {option}'", "deny")
            self.assert_decision(role, f"{self.entry} {self.workspace} > /etc/init.log", "deny")

    def test_home_relative_paths_accept_equals_and_redirect_only_when_read_only(self):
        for role in policy.ROLES:
            for args in ("--config=~/demo_ws/sf.toml", "--home=~/demo", "--config ~/demo_ws/sf.toml 2>&1", "--home ~/demo 2>/dev/null"):
                self.assert_decision(role, f"{self.entry} {self.workspace} {args}", "allow")
                for option in ("--delegated-upgrade", "--grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                    self.assert_decision(role, f"{self.entry} {self.workspace} {args} {option}", "deny")

    def test_read_only_init_with_home_relative_workspace_stays_allowed(self):
        for role in policy.ROLES:
            for option in ("", " --json"):
                self.assert_decision(role, f"{self.entry} --ws ~/demo_ws{option}", "allow")

    def test_read_only_item_check_with_home_relative_workspace_stays_allowed(self):
        for role in policy.ROLES:
            for arguments in ("--ws ~/demo_ws --only trust", "--only trust --ws ~/demo_ws"):
                self.assert_decision(role, f"{self.entry} {arguments}", "allow")

    def test_mentioning_upgrade_options_without_running_init_is_allowed(self):
        for option in ("--delegated-upgrade", "--grant-upgrade"):
            for role in policy.ROLES:
                self.assert_decision(role, f"grep -n -- {option} herdr-tracks/init/init.py", "allow")
            self.assert_decision("admin", f"git commit -m 'docs: init.py 的 {option} 說明'", "allow")

    def test_delegation_management_is_denied_from_any_entry(self):
        for cmd in (
            "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --grant-upgrade",
            "python3 -I /other/herdr-tracks/init/init.py --ws /w/demo_ws --revoke-upgrade",
            "python3 -I /w/demo_ws/.herdr-tracks/app/init/init.py --ws /w/demo_ws --grant-upgrade",
            "/usr/bin/python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --grant-upgrade",
            "timeout 60 python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --revoke-upgrade",
            "bash -c 'python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --grant-upgrade'",
            "python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws '--grant-upgrade'",
            "python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --restore-upgrade=backup",
            "python3 -I /w/skill/herdr-tracks/init/init.py --ws /w/demo_ws --delegated-upgrade --grant-upgrade",
        ):
            for role in policy.ROLES:
                self.assert_decision(role, cmd, "deny")


class DenyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_apply_or_yes_is_denied_for_every_agent_role_with_reason_and_correct_way(self):
        for role in AGENT_ROLES:
            for cmd in DENIED:
                v, why = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                self.assertEqual(v, "deny", f"{role}: {cmd}")
                self.assertIn("終端機", why, cmd)
                self.assertIn("init.py --ws", why, cmd)

    def test_read_only_dry_run_and_help_are_allowed(self):
        for cmd in ALLOWED:
            for role in ("builder", "admin"):
                if role == "builder" and cmd.startswith("git commit"):
                    role = "admin"
                v, why = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                self.assertEqual(v, "allow", f"{role}: {cmd}: {why}")

    def test_cli_exit_code_2_with_reason_and_fix_example(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "check-command", "--role", "builder", "--cwd", CWD, "--ws", CTX["ws"],
                            "--worktree", CTX["worktree"], DENIED[0]], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("互動模式", p.stderr)


if __name__ == "__main__":
    unittest.main()
