import importlib.util
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
HOOK = os.path.join(HERE, "..", "hooks", "no_edit_guard.py")
sys.path.insert(0, HERE)
from test_policy_no_edit import ALLOWED, DENIED  # noqa: E402


def run_hook(command, tool="Bash", raw=None, agent=False):
    env = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
    if agent:
        env["HERDR_TRACKS_AGENT"] = "1"
    data = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    p = subprocess.run([sys.executable, "-I", HOOK], input=data, capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


class NoEditGuardTest(unittest.TestCase):
    def test_only_simple_literal_label_removals_pass(self):
        for cmd in ("gh issue edit 5 --remove-label bug",
                    "GH_TOKEN=fixed gh pr edit 12 --remove-label type:bug,area/ui-2",
                    "GH_TOKEN=$(gh auth token --user example) gh issue edit 5 --remove-label docs"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 0)

        for label in ("needs-decision", "bug"):
            edit = f"gh issue edit 5 --remove-label {label}"
            for cmd in (f"bash -euo pipefail -c '{edit}'",
                        f"bash -ceuo pipefail '{edit}'",
                        f"gh issue edit $(echo 5) --remove-label {label}",
                        f"gh issue edit `echo 5` --remove-label {label}",
                        f"gh issue edit 5 --remove-label $'{label}'",
                        f"gh issue edit 5 --remove-label={{{label},{{bug,docs}}}}",
                        f"bash <<<'{edit}'",
                        f"bash -c $'{edit}'",
                        f"gh api /graphql -f query='mutation {{ removeLabelsFromLabelable(input: "
                        f'{{labelableId: "x", labelIds: ["{label}"]}}) {{ clientMutationId }} }}\''):
                with self.subTest(cmd=cmd):
                    rc, err = run_hook(cmd)
                    self.assertEqual(rc, 2)
                    self.assertIn("--remove-label", err)
                    if label == "needs-decision":
                        self.assertIn("coordinator.py decide", err)

    def test_quotes_backslashes_and_case_cannot_hide_label_removal(self):
        for cmd in ("g''h issue edit 5 --remove-label needs-decision",
                    "g\\h issue edit 5 --remove-label needs-decision",
                    "gh issue edit 5 --remove-la\\bel bug",
                    "gh issue edit 5 --REMOVE-LABEL bug",
                    "gh api graphql -f query='mutation { CLEARLABELSFROMLABELABLE }'"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("--remove-label", err)

    def test_label_removal_outside_single_literal_edit_is_rejected(self):
        for cmd in ("L=needs-decision; gh issue edit 5 --remove-label $L",
                    'gh issue edit 5 --remove-label "$L"',
                    "echo needs-decision | xargs gh issue edit 5 --remove-label",
                    "echo 'gh issue edit 5 --remove-label needs-decision' | bash",
                    "gh issue edit 5 --remove-label bug | cat",
                    "gh issue edit 5 --remove-label bug && echo ok",
                    "gh issue edit 5 --remove-label bug; gh issue edit 6 --remove-label docs",
                    "gh issue edit https://github.com/o/r/issues/5 --remove-label bug",
                    "gh issue edit 5 --remove-label needs_triage",
                    "GH_TOKEN=$(cat token) gh issue edit 5 --remove-label bug",
                    "GH_HOST=example gh issue edit 5 --remove-label bug"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("--remove-label", err)

    def test_api_dynamic_method_or_path_cannot_hide_label_removal(self):
        path = "repos/o/r/issues/5/labels/needs-decision"
        dynamic_path = "repos/o/r/l$'abels'/needs-decision"
        for cmd in (f"gh api -X $'DELETE' {path}",
                    "gh api -X {DELETE,-i} " + path,
                    f"M=DELETE; gh api -X $M {path}",
                    f"gh api -X DELETE {dynamic_path}",
                    f"gh api -X $'DELETE' {dynamic_path}"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertIn("--remove-label", err)

    def test_api_unresolved_method_on_labels_or_unresolved_path_is_rejected(self):
        path = "repos/o/r/issues/5/labels/needs-decision"
        for cmd in (f"gh api -X `echo DELETE` {path}",
                    f"gh api --method $M {path}",
                    f"gh api --method=$M {path}",
                    "gh api -X $M $P"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertIn("--remove-label", err)

    def test_api_delete_or_put_on_unresolved_path_is_rejected(self):
        for cmd in ("gh api -X DELETE $P",
                    "gh api -X DELETE `cat path`",
                    "gh api -X DELETE repos/o/r/{labels,x}/needs-decision",
                    "gh api -X PUT $P -f 'labels[]=bug'"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertIn("--remove-label", err)

    def test_api_delete_on_any_labels_path_is_rejected(self):
        for cmd in ("gh api -X DELETE repos/o/r/labels/needs-decision",
                    "gh api --method delete repos/o/r/labels/bug",
                    "bash <<<'gh api -X DELETE repos/o/r/issues/5/labels/needs-decision'"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("--remove-label", err)

    def test_graphql_endpoint_with_leading_slash_blocks_label_removal(self):
        query = 'mutation { removeLabelsFromLabelable(input: {labelableId: "x", labelIds: ["y"]}) { clientMutationId } }'
        rc, err = run_hook(f"gh api /graphql -f query='{query}'")
        self.assertEqual(rc, 2)
        self.assertIn("coordinator.py decide", err)
        self.assertEqual(run_hook("gh api /graphql -f query='{ viewer { login } }'")[0], 0)

    def test_csv_quoted_escalation_label_cannot_be_removed(self):
        rc, err = run_hook("""gh issue edit 5 --remove-label '"needs-decision"'""")
        self.assertEqual(rc, 2)
        self.assertIn("coordinator.py decide", err)

    def test_shell_syntax_cannot_hide_escalation_label_removal(self):
        for cmd in ("gh issue edit 5 --remove-label needs-decision>/dev/null",
                    "gh issue edit 5 --remove-label=needs-{decision,info}",
                    "gh issue edit 5 \\\n--remove-label needs-decision",
                    "bash -o pipefail -c 'gh issue edit 5 --remove-label needs-decision'"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_redirection_between_arguments_cannot_hide_label_removal(self):
        for form in ("gh issue edit 5 2>&1 --remove-label {}",
                     "gh issue edit 5 >&2 --remove-label {}",
                     "gh issue edit 5 &>/dev/null --remove-label {}",
                     "gh 2>/dev/null issue edit 5 --remove-label {}",
                     "gh issue 2>/dev/null edit 5 --remove-label {}"):
            with self.subTest(form=form):
                rc, err = run_hook(form.format("needs-decision"))
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertEqual(run_hook(form.format("bug"))[0], 2)
        rc, err = run_hook("gh api 2>&1 -X DELETE repos/o/r/issues/5/labels/needs-decision")
        self.assertEqual(rc, 2)
        self.assertIn("coordinator.py decide", err)

    def test_shell_option_order_cannot_hide_label_removal(self):
        for options in ("--norc -c", "-O extglob -c", "--rcfile x -c", "-c -e", "-c --", "+e -c"):
            with self.subTest(options=options):
                rc, err = run_hook(f"bash {options} 'gh issue edit 5 --remove-label needs-decision'")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertEqual(run_hook(f"bash {options} 'gh issue edit 5 --remove-label bug'")[0], 2)

    def test_edit_option_values_before_action_cannot_hide_label_removal(self):
        for option in ("-m v1", "--type Bug", "--parent 42"):
            with self.subTest(option=option):
                rc, err = run_hook(f"gh issue {option} edit 5 --remove-label needs-decision")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_api_header_before_endpoint_cannot_hide_label_removal(self):
        path = "repos/o/r/issues/5/labels"
        for flag in ("-H", "--header"):
            for request in (f"-X DELETE {path}/needs-coordinator", f"-X PUT {path} -f 'labels[]=bug'"):
                with self.subTest(flag=flag, request=request):
                    rc, err = run_hook(f"gh api {flag} 'Accept: application/vnd.github+json' {request}")
                    self.assertEqual(rc, 2)
                    self.assertIn("coordinator.py decide", err)

    def test_api_escalation_removal_directs_to_decide(self):
        path = "repos/o/r/issues/5/labels"
        for cmd in (f"gh api -X DELETE {path}/needs-coordinator",
                    f"gh api {path}/needs-decision --method=DELETE",
                    f"gh api -XDELETE {path}"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_api_short_method_forms_cannot_bypass_escalation_removal(self):
        for method in ("-X=DELETE", "-iX DELETE", "-iXDELETE"):
            with self.subTest(method=method):
                rc, err = run_hook(f"gh api {method} repos/o/r/issues/5/labels/needs-decision")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_api_option_values_cannot_hide_label_removal(self):
        path = "repos/o/r/issues/5/labels"
        for option in ("-q .a/b", "--jq .a/b", "-t a/b", "-f k=a/b", "-F k=a/b"):
            with self.subTest(option=option):
                rc, err = run_hook(f"gh api -X DELETE {option} {path}/needs-decision")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
        add = f"gh api -H 'Accept: application/vnd.github+json' {path} -f 'labels[]=bug'"
        self.assertEqual(run_hook(add)[0], 0)

    def test_edit_cannot_remove_escalation_labels(self):
        for cmd in ("gh issue edit 5 --remove-label needs-decision",
                    "gh pr edit 5 --remove-label=needs-info",
                    "gh issue edit 5 --remove-label 'bug,ready-for-human'",
                    "bash -c 'gh issue edit 5 --remove-label bug --remove-label needs-coordinator'"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_escalation_label_case_variants_cannot_be_removed(self):
        for cmd in ("gh issue edit 5 --remove-label Needs-Decision",
                    "gh pr edit 5 --remove-label=READY-FOR-HUMAN"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_graphql_label_removal_directs_to_decide(self):
        for call in ('removeLabelsFromLabelable(input: {labelableId: "x", labelIds: ["y"]})',
                     'clearLabelsFromLabelable(input: {labelableId: "x"})'):
            with self.subTest(call=call):
                rc, err = run_hook(f"gh api graphql -f query='mutation {{ {call} {{ clientMutationId }} }}'")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_legacy_escalation_label_cannot_be_removed(self):
        legacy_label = "needs-" + "owner"
        rc, err = run_hook(f"gh issue edit 5 --remove-label {legacy_label}")
        self.assertEqual(rc, 2)
        self.assertIn("coordinator.py decide", err)

    def test_replacing_all_labels_through_api_directs_to_decide(self):
        rc, err = run_hook("gh api -X PUT repos/o/r/issues/5/labels -f 'labels[]=bug'")
        self.assertEqual(rc, 2)
        self.assertIn("coordinator.py decide", err)

    def test_repo_flag_before_edit_cannot_bypass_escalation_removal(self):
        for group in ("issue -R o/r", "pr --repo o/r", "issue --repo=o/r"):
            with self.subTest(group=group):
                rc, err = run_hook(f"gh {group} edit 5 --remove-label needs-decision")
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertEqual(run_hook(f"gh {group} edit 5 --remove-label bug")[0], 2)

    def test_flags_before_subcommand_cannot_bypass_escalation_removal(self):
        for form in ("gh issue --remove-label {} edit 5",
                     "gh pr --remove-label={} edit 5",
                     "gh -R o/r issue edit 5 --remove-label {}",
                     "gh --repo o/r issue edit 5 --remove-label {}",
                     "gh --repo=o/r pr edit 5 --remove-label {}"):
            with self.subTest(form=form):
                rc, err = run_hook(form.format("needs-decision"))
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)
                self.assertEqual(run_hook(form.format("bug"))[0], 2)

    def test_edits_blocked_with_reason_in_and_out_of_agent_pane(self):
        for agent in (True, False):
            for cmd in DENIED:
                rc, err = run_hook(cmd, agent=agent)
                self.assertEqual(rc, 2, cmd)
                self.assertIn("不得編輯", err, cmd)

    def test_labels_assignees_and_new_comments_pass(self):
        for cmd in ALLOWED:
            if cmd == "gh issue edit 5 --remove-label needs-decision":
                cmd = "gh issue edit 5 --remove-label needs-triage"
            self.assertEqual(run_hook(cmd)[0], 0, cmd)
        cmd = "python3 -I use/coordinator.py decide --config sf.toml --issue 5 --kind approve --basis '#5' 同意"
        self.assertEqual(run_hook(cmd)[0], 0)

    def test_other_label_changes_not_mistaken_for_escalation_removal(self):
        add = 'mutation { addLabelsToLabelable(input: {labelableId: "x", labelIds: ["y"]}) { clientMutationId } }'
        for cmd in ("gh issue edit 5 --remove-label needs-decision-later",
                    "gh issue edit 5 --remove-label needs-triage --add-label needs-decision",
                    "gh issue edit 5 --remove-label bug --add-label Needs-Decision",
                    "gh api repos/o/r/issues/5/labels -f 'labels[]=needs-decision'",
                    f"gh api graphql -f query='{add}'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 0)

    def test_commands_unrelated_to_label_removal_keep_existing_result(self):
        for cmd in ("git commit -m 'docs: 說明 --remove-label'",
                    "gh api repos/o/r/labels",
                    "gh issue edit 5 --add-label bug | cat",
                    "gh pr edit 3 --base agent && gh pr view 3"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 0)

    def test_shell_characters_outside_removal_method_and_path_keep_api_calls_allowed(self):
        token = "GH_TOKEN=$(gh auth token --user example) "
        path = "repos/o/r/issues/5/labels"
        for cmd in (f"{token}gh api {path}",
                    f"{token}gh api -X POST {path} -f 'labels[]=bug'",
                    f'gh api {path} -f "labels[]=$L"',
                    f"gh api --method GET {path} --jq '.[] | {{name}}'",
                    "gh api -X GET repos/$R/issues/5/labels",
                    f"{token}gh api -X DELETE repos/o/r/git/refs/heads/x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 0)

    def test_unresolved_api_method_without_separate_path_is_rejected(self):
        path = "repos/o/r/issues/5/labels/needs-decision"
        for cmd in (f'M="DELETE {path}"; gh api -X $M',
                    f"gh api -X $(echo DELETE {path})"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 2)

    def test_backtick_or_brace_api_method_without_separate_path_is_rejected(self):
        path = "repos/o/r/issues/5/labels/needs-decision"
        for cmd in (f"gh api -X `echo DELETE {path}`",
                    f"gh api -X {{DELETE,{path}}}"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_multiline_get_cannot_override_previous_api_method(self):
        for first in ("gh api -X $M repos/o/r/issues/5/labels/needs-decision",
                      "gh api -X DELETE $P"):
            for separator in (" &&\n", ";\n", "\n\n"):
                cmd = f"{first}{separator}gh api -X GET repos/o/r/issues/5"
                with self.subTest(cmd=cmd):
                    self.assertEqual(run_hook(cmd)[0], 2)

    def test_operator_runs_with_newline_separate_api_calls(self):
        first = "gh api -X $M repos/o/r/issues/5/labels/needs-decision"
        for before, separator in (("", " ||\n"), ("", " |\n"), ("", " &\n"), ("(", ");\n")):
            cmd = f"{before}{first}{separator}gh api -X GET repos/o/r/issues/5"
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_nested_substitution_cannot_hide_api_label_removal(self):
        for cmd in ("gh api -X $( (echo DELETE) ) repos/o/r/issues/5/labels/needs-decision",
                    "gh api $( (cat f) ) -X DELETE"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_api_call_cut_short_inside_substitution_is_rejected(self):
        for cmd in ("gh api -X $(echo ')' | tr ')' x) repos/o/r/issues/5/labels/needs-decision",
                    "gh api $(echo ')' | tr ')' x) -X DELETE"):
            with self.subTest(cmd=cmd):
                rc, err = run_hook(cmd)
                self.assertEqual(rc, 2)
                self.assertIn("coordinator.py decide", err)

    def test_label_removal_cannot_carry_content_edit(self):
        for cmd in ("gh issue edit 5 --remove-label bug --body x",
                    "gh pr edit 3 --remove-label bug --title x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 2)

    def test_shell_and_csv_syntax_with_other_labels_is_rejected(self):
        for cmd in ("gh issue edit 5 --remove-label bug>/dev/null",
                    "gh issue edit 5 --remove-label bug 2>&1",
                    "gh issue edit 5 --remove-label={bug,docs}",
                    "gh issue edit 5 --remove-label bug --add-label=needs-{decision,info}",
                    "gh issue edit 5 \\\n--remove-label bug",
                    "bash -o pipefail -c 'gh issue edit 5 --remove-label bug'",
                    """gh issue edit 5 --remove-label '"bug"'""",
                    """gh issue edit 5 --remove-label bug --add-label '"needs-decision"'"""):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_hook(cmd)[0], 2)

    def test_wrapped_and_chained_forms_blocked(self):
        for cmd in ("bash -c 'gh issue edit 5 --body x'",
                    "sh -lc \"echo hi && gh pr edit 3 --title t\"",
                    "GH_TOKEN=$(gh auth token --user a) gh issue edit 5 --body x",
                    "git fetch && gh pr edit 3 --title t",
                    "echo $(gh issue edit 5 --body x)",
                    "gh api repos/o/r/issues/5 -XPATCH -f body=x",
                    "gh api repos/o/r/issues/comments/9 -X DELETE",
                    "gh api repos/o/r/issues/5 -f body=x",
                    "gh api repos/o/r/issues/comments/9 --input f.json"):
            self.assertEqual(run_hook(cmd)[0], 2, cmd)

    def test_unknown_edit_flag_blocked_fail_closed(self):
        self.assertEqual(run_hook("gh issue edit 5 --add-label x --some-new-flag y")[0], 2)

    def test_unparseable_gh_command_blocked_but_plain_text_passes(self):
        self.assertEqual(run_hook("gh issue edit 5 --body 'oops")[0], 2)
        self.assertEqual(run_hook("echo 'unbalanced")[0], 0)

    def test_invalid_input_blocked_fail_closed(self):
        self.assertEqual(run_hook("", raw="not json")[0], 2)
        self.assertEqual(run_hook("", raw=json.dumps({"tool_name": "Bash", "tool_input": {"command": 5}}))[0], 2)
        self.assertEqual(run_hook("", raw=json.dumps(["x"]))[0], 2)

    def test_non_bash_tool_and_unrelated_commands_pass(self):
        self.assertEqual(run_hook("gh issue edit 5 --body x", tool="Read")[0], 0)
        for cmd in ("git status", "gh pr view 3", "gh api repos/o/r/issues/5", "gh api repos/o/r/issues/5/comments -f body=x",
                    'git commit -m "docs: 說明 gh issue edit 5 --body x 已禁止"'):
            self.assertEqual(run_hook(cmd)[0], 0, cmd)

    def test_decide_is_importable(self):
        spec = importlib.util.spec_from_file_location("no_edit_guard", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.decide("gh issue edit 5 --body x")[0], "deny")
        self.assertEqual(mod.decide("gh issue edit 5 --add-label bug")[0], "allow")


if __name__ == "__main__":
    unittest.main()
