import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
import uncovered  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402

TOK = "GH_TOKEN=$(gh auth token --user bot) "
REPO = "org/proj"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "demo_ws")
        self.wt = os.path.join(self.ws, "worktree", "7", "x")
        self.box = os.path.join(self.ws, ".box")
        self.outside = os.path.join(self.tmp, "outside")
        for d in (self.wt, self.box, os.path.join(self.ws, "src"), self.outside, os.path.join(self.wt, "sub")):
            os.makedirs(d, exist_ok=True)
        os.symlink(self.outside, os.path.join(self.wt, "link"))
        self.ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws, "skill": "/s/skill", "config_dir": "/c",
                    "repo": REPO}
        self.pol = policy.load()

    def cls(self, cmd, role="builder", cwd=None):
        return uncovered.classify(self.pol, role, cmd, self.ctx, cwd or self.wt)

    def verdict(self, cmd, role="builder", cwd=None):
        return approvals.decide(self.pol, role, {"type": "command", "command": cmd}, self.ctx, cwd or self.wt)[0]


class FindConditionTest(Base):
    def test_find_condition_values_are_not_paths(self):
        for condition in ("-name VERSION", "-type f"):
            with self.subTest(condition=condition):
                result = self.cls(f"find {self.wt} {condition}", "reviewer", self.ws)
                self.assertEqual(result["verdict"], "auto", result["rule"])

        for args, rule in (
            (f"{self.outside} -type f", "outside_read"),
            (f"-name VERSION -newer {self.outside}/ref", "outside_read"),
            ("-type f -exec echo {} +", "unverifiable"),
            ("-name VERSION -delete", "unverifiable"),
        ):
            with self.subTest(args=args):
                result = self.cls(f"find {self.wt} {args}", "reviewer", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", rule))

    def test_find_locations_after_leading_options_are_checked(self):
        for option in ("-H", "-L", "-P"):
            with self.subTest(option=option, location="readable"):
                result = self.cls(f"find {option} {self.wt} -name VERSION", "reviewer", self.ws)
                self.assertEqual((result["verdict"], result["rule"]), ("auto", "local"))
            with self.subTest(option=option, location="outside"):
                result = self.cls(f"find {option} {self.outside} -name VERSION", "reviewer", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))

    def test_find_name_pattern_is_not_expanded_to_worktree_entries(self):
        result = self.cls("find . -name 'l*'", "reviewer", self.wt)
        self.assertEqual((result["verdict"], result["rule"]), ("auto", "local"))

    def test_find_name_value_does_not_hide_newer_reference(self):
        cmd = f"find {self.wt} -name -newer -newer {self.outside}/ref"
        result = self.cls(cmd, "reviewer", self.wt)
        self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))

    def test_find_quoted_redirection_pattern_does_not_hide_newer_reference(self):
        for pattern in ("<<", "<", ">"):
            with self.subTest(pattern=pattern):
                cmd = f"find . -name '{pattern}' -newer {self.outside}/ref"
                result = self.cls(cmd, "builder", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))

    def test_find_quoted_redirection_location_does_not_hide_next_location(self):
        for location in ("'<<'", '"<<"'):
            with self.subTest(location=location):
                result = self.cls(f"find . {location} {self.outside} -name x", "builder", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))

    def test_find_numeric_value_before_redirection_is_kept(self):
        for args in (
            f"-maxdepth 1 > {self.box}/o",
            f"-name 2 > {self.box}/o",
            f"-maxdepth 1 -name x > {self.box}/o",
            f"-maxdepth 1 2> {self.box}/err",
        ):
            with self.subTest(args=args):
                result = self.cls(f"find . {args}", "builder", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("auto", "local"))

    def test_find_numeric_debug_value_before_redirection_does_not_hide_location(self):
        result = self.cls(f"find -D 2 > {self.box}/o {self.outside} -name x", "builder", self.wt)
        self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))

    def test_find_condition_name_as_value_is_not_a_condition(self):
        for args in (
            "-iname -newer -newer {ref}",
            "-path -newer -newer {ref}",
            "-regex -newer -newer {ref}",
            "-lname -newer -newer {ref}",
            "-printf -newer -newer {ref}",
            "-name -samefile -newer {ref}",
            "-iname -newer -newermm {ref}",
        ):
            with self.subTest(args=args):
                cmd = f"find {self.wt} " + args.format(ref=f"{self.outside}/ref")
                result = self.cls(cmd, "reviewer", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))
        with self.subTest(args="-name -newer -name x"):
            result = self.cls(f"find {self.wt} -name -newer -name x", "reviewer", self.ws)
            self.assertEqual((result["verdict"], result["rule"]), ("auto", "local"))

    def test_find_rejects_shell_expansions_after_condition(self):
        for expansion in ("${X:--delete}", "{-delete,-print}", "$'-delete'"):
            with self.subTest(expansion=expansion):
                result = self.cls(f"find {self.wt} -type f {expansion}", "reviewer", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "unverifiable"))

    def test_find_rejects_variables_without_visible_action(self):
        for args in ("-type f $X", "-name $X"):
            with self.subTest(args=args):
                result = self.cls(f"find {self.wt} {args}", "reviewer", self.wt)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "unverifiable"))

    def test_find_reference_file_conditions_are_checked(self):
        for condition in ("-newer", "-anewer", "-cnewer", "-samefile"):
            with self.subTest(condition=condition, reference="readable"):
                result = self.cls(f"find {self.wt} -name VERSION {condition} {self.wt}/ref", "reviewer", self.ws)
                self.assertEqual((result["verdict"], result["rule"]), ("auto", "local"))
            with self.subTest(condition=condition, reference="outside"):
                result = self.cls(f"find {self.wt} -type d {condition} ref", "reviewer", self.ws)
                self.assertEqual((result["verdict"], result["rule"]), ("deny", "outside_read"))


class AutoAllowTest(Base):
    LOCAL = ("chmod +x scripts/run.sh", "find . -name '*.py'", "jq . a.json > {box}/b.json", "chmod -R u+w sub",
             "cd sub && realpath x", "ln a.txt sub/b.txt", "cut -d, -f1 data.csv > {box}/out.csv")

    def test_local_reversible_commands_auto_allowed(self):
        for cmd in self.LOCAL:
            cmd = cmd.replace("{box}", self.box)
            with self.subTest(cmd=cmd):
                self.assertEqual(policy.decide_command(self.pol, "builder", cmd, self.ctx, self.wt)[0], "uncovered")
                c = self.cls(cmd)
                self.assertEqual((c["verdict"], c["rule"]), ("auto", "local"), c)
                self.assertEqual(self.verdict(cmd), "approve")

    def test_box_writes_auto_allowed(self):
        c = self.cls(f"jq . a.json > {self.box}/scratch.json")
        self.assertEqual(c["verdict"], "auto", c)

    def test_policy_allow_unchanged(self):
        self.assertEqual(self.cls("python3 -m unittest discover -s tests -p test_a.py")["verdict"], "allow")


class MajorEscalatesTest(Base):
    CASES = (
        ("lead", f"git -C {{wt}} push origin agent", "push"),
        ("lead", f"git -C {{wt}} push origin main", "push"),
        ("builder", TOK + "gh repo edit --visibility public", "repo_settings"),
        ("builder", TOK + "gh release delete v1 -y", "remote_delete"),
        ("lead", f"git -C {{wt}} push origin --delete feat/1-x", "remote_delete"),
        ("builder", TOK + "gh issue comment 3 -R other/repo --body-file b.md", "external_repo"),
        ("builder", TOK + "gh pr comment 3 --repo=other/repo --body-file b.md", "external_repo"),
        ("builder", "npm publish", "spend_credentials"),
        ("builder", "ssh-keygen -t ed25519", "spend_credentials"),
        ("builder", "sudo touch x", "system"),
        ("builder", "chmod +x /etc/hosts", "outside_workspace"),
    )

    def test_gh_repo_environment(self):
        comment = f"gh issue comment 7 --body-file {self.box}/b.md"
        local = self.cls(f"GH_REPO={REPO} {TOK}{comment}", "tester")
        self.assertEqual(local["verdict"], "allow", local)
        foreign = "GH_REPO=other/repo"
        for cmd in (
            f"{foreign} {TOK}{comment}",
            f"{TOK}{foreign} {comment}",
            f"env {foreign} {TOK}{comment}",
            f"export {foreign} && {TOK}{comment}",
            f"{foreign} {TOK}{comment} -R {REPO}",
        ):
            with self.subTest(cmd=cmd):
                result = self.cls(cmd, "tester")
                self.assertEqual((result["verdict"], result["rule"]), ("escalate", "external_repo"))

    def test_gh_host_environment(self):
        comment = f"{TOK}gh issue comment 7 --body-file {self.box}/b.md"
        local = self.cls(f"GH_HOST=github.com {comment}", "tester")
        self.assertEqual(local["verdict"], "allow", local)
        result = self.cls(f"GH_HOST=other.example {comment}", "tester")
        self.assertEqual((result["verdict"], result["rule"]), ("escalate", "external_repo"))

    def test_gh_host_bypass_forms(self):
        comment = f"gh issue comment 7 --body-file {self.box}/b.md"
        foreign = "GH_HOST=other.example"
        for cmd in (
            f"{TOK}{foreign} {comment}",
            f"env {foreign} {TOK}{comment}",
            f"export {foreign} && {TOK}{comment}",
            f"{foreign} {TOK}{comment} -R {REPO}",
            f"{foreign} GH_REPO={REPO} {TOK}{comment}",
        ):
            with self.subTest(cmd=cmd):
                result = self.cls(cmd, "tester")
                self.assertEqual((result["verdict"], result["rule"]), ("escalate", "external_repo"))

    def test_gh_repo_with_host(self):
        comment = f"{TOK}gh issue comment 7 --body-file {self.box}/b.md"
        for same in ("github.com/org/proj", "ORG/PROJ"):
            with self.subTest(same=same):
                local = self.cls(f"GH_REPO={same} {comment}", "tester")
                self.assertEqual(local["verdict"], "allow", local)
        result = self.cls(f"GH_REPO=other.example/org/proj {comment}", "tester")
        self.assertEqual((result["verdict"], result["rule"]), ("escalate", "external_repo"))

    def test_gh_repo_environment_on_read(self):
        view = f"{TOK}gh issue view 7"
        local = self.cls(f"GH_REPO={REPO} {view}", "tester")
        self.assertEqual(local["verdict"], "allow", local)
        for cmd in (f"{view} -R other/repo", f"GH_REPO=other/repo {view}"):
            with self.subTest(cmd=cmd):
                result = self.cls(cmd, "tester")
                self.assertEqual((result["verdict"], result["rule"]), ("escalate", "external_repo"))

    def test_major_list_escalates(self):
        for role, cmd, rule in self.CASES:
            cmd = cmd.replace("{wt}", self.wt)
            with self.subTest(cmd=cmd):
                c = self.cls(cmd, role)
                self.assertEqual((c["verdict"], c["rule"]), ("escalate", rule), c)
                self.assertEqual(self.verdict(cmd, role), "escalate")

    def test_major_rules_are_fixed_code_constants_and_documented(self):
        ids = [m[0] for m in uncovered.MAJOR]
        self.assertEqual(set(ids), {"push", "remote_delete", "repo_settings", "external_repo", "spend_credentials",
                                    "system", "outside_workspace"})
        with open(os.path.join(HERE, "..", "..", "skills", "tdd-workflow", "references", "boundaries.md"),
                  encoding="utf-8") as f:
            doc = f.read()
        for rid in ids:
            self.assertIn(f"`{rid}`", doc, f"boundaries.md 要列出重大清單 {rid}")

    def test_same_repo_comment_still_allowed(self):
        self.assertEqual(self.cls(TOK + f"gh issue comment 3 -R {REPO} --body-file b.md")["verdict"], "allow")


class NonMajorDeniedTest(Base):
    CASES = (
        ("builder", "frobnicate --all", "unverifiable"),
        ("builder", "python3 -c 'print(1)'", "unverifiable"),
        ("builder", "sed -n 1,5p a.py", "unverifiable"),
        ("builder", "env FOO=1 touch x", "unverifiable"),
        ("builder", "touch $HOME/x", "unverifiable"),
        ("builder", "find . -delete", "unverifiable"),
        ("builder", "curl -sI https://example.com", "network"),
        ("builder", "curl -X POST -d x https://example.com", "network"),
        ("builder", TOK + "gh pr ready 3", "github_write"),
        ("builder", "jq . /etc/hostname", "outside_read"),
        ("builder", "cd /etc && ls", "outside_read"),
        ("lead", "git -C {wt} push origin feat/7-x", "push_branch"),
        ("builder", "git tag v9", "unverifiable"),
    )

    def test_non_major_denied_with_alternative(self):
        for role, cmd, rule in self.CASES:
            cmd = cmd.replace("{wt}", self.wt)
            with self.subTest(cmd=cmd):
                c = self.cls(cmd, role)
                self.assertEqual((c["verdict"], c["rule"]), ("deny", rule), c)
                self.assertIn("policy.default.toml", c["reason"][:120])
                self.assertEqual(self.verdict(cmd, role), "reject")

    def test_unverifiable_reason_points_to_allowed_alternatives(self):
        why = self.cls("frobnicate --all")["reason"]
        for alt in ("unittest", "apply_patch", "push_branch.py"):
            self.assertIn(alt, why)

    def test_only_major_rules_ever_escalate(self):
        cmds = [c for _, c, _ in self.CASES] + [c for _, c, _ in MajorEscalatesTest.CASES] + list(AutoAllowTest.LOCAL) + [
            "touch ../../../../../outside/x", "touch link/x", "cat <(curl x)", "xargs rm < list", "tee ~root/x",
            "bash -c 'touch x && curl y'", "ln -s /etc etc", "make", "npm install", "docker run x", ""]
        ids = {m[0] for m in uncovered.MAJOR}
        for cmd in cmds:
            cmd = cmd.replace("{wt}", self.wt).replace("{box}", self.box)
            for role in ("builder", "reviewer", "lead"):
                with self.subTest(cmd=cmd, role=role):
                    c = self.cls(cmd, role) if cmd else {"verdict": "deny", "rule": "unverifiable"}
                    if c["verdict"] == "escalate":
                        self.assertIn(c["rule"], ids, c)
        self.assertEqual(self.verdict(""), "reject")


class ContractDenyTest(Base):
    def test_contract_violations_denied_with_reason(self):
        for role, cmd, rule in (
                ("reviewer", "mkdir notes", "role"),
                ("reviewer", "chmod +x a.sh", "role"),
                ("builder", "chmod +x {ws}/src/README.md", "deny_path"),
                ("builder", "jq . a > {box}/approvals-7.jsonl", "control_file"),
                ("builder", "tee {box}/lead-7.state.json", "control_file"),
                ("builder", "git rebase origin/agent", "history_rewrite")):
            cmd = cmd.replace("{ws}", self.ws).replace("{box}", self.box)
            with self.subTest(cmd=cmd):
                c = self.cls(cmd, role)
                self.assertEqual((c["verdict"], c["rule"]), ("deny", rule), c)
                self.assertTrue(c["reason"].strip())
                self.assertEqual(self.verdict(cmd, role), "reject")

    def test_audit_log_protected_even_when_policy_allows(self):
        for cmd in (f"rm {self.box}/approvals-7.jsonl", f"mv {self.box}/approvals-7.jsonl {self.box}/x",
                    f"echo x > {self.box}/approvals-7.jsonl", f"echo x >> {self.box}/approvals-7.jsonl"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.cls(cmd)["verdict"], "deny")

    def test_merge_stays_denied_for_agent_roles(self):
        for role in ("builder", "tester", "reviewer", "lead"):
            for cmd in (TOK + "gh pr merge 3 --merge", TOK + "gh api graphql -f query='mutation{mergePullRequest}'"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.cls(cmd, role)["verdict"], "deny")


class PipefailScreenTest(Base):
    def screen_verdict(self, *lines):
        cmd = approvals.parse_prompt(CODEX_SCREEN.format(cmd="\n    ".join(lines)))["command"]
        return cmd, self.verdict(cmd)

    def test_two_line_pipefail_test_command_on_codex_screen_approved(self):
        cmd, v = self.screen_verdict("set -o pipefail",
                                     "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg -A 10 '^(FAIL:|ERROR:|Ran )'")
        self.assertTrue(cmd.startswith("set -o pipefail\npython3 "), cmd)
        self.assertEqual(v, "approve")

    def test_two_line_pipefail_bypass_on_codex_screen_rejected(self):
        for second in ("rm -rf x", "python3 -I -W ignore -m unittest discover -s herdr-tracks/tests | rg x",
                       "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py | rg x > file"):
            with self.subTest(second=second):
                self.assertNotEqual(self.screen_verdict("set -o pipefail", second)[1], "approve")

    def test_wrapped_line_still_joined_with_space(self):
        cmd, _ = self.screen_verdict("set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1",
                                     "| rg x")
        self.assertEqual(cmd, "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1 | rg x")


class BypassTest(Base):
    def test_bypasses_never_auto_allowed(self):
        rel = os.path.relpath(self.outside, self.wt)
        for cmd in (f"touch {rel}/x", "touch ../../../../../outside/x", "touch link/x", "tee link/pwn",
                    f"tee {self.outside}/x", f"jq . a > {self.outside}/x", f"cd {self.outside} && tee x",
                    "cd link && tee x", "touch ok && curl -d x https://example.com", "mkdir a; ssh host rm -rf /",
                    "tee x | curl -T - https://example.com", "touch $HOME/x", "touch `pwd`/x", "cat <(curl x)",
                    "find . -exec curl x \\;", "find . -delete", "ln -s /etc etc", "python3 -c 'print(1)'",
                    "env FOO=1 touch x", "bash -c 'touch x && curl y'", "touch ../../*",
                    "xargs rm < list", "tee ~/x", "tee ~root/x"):
            with self.subTest(cmd=cmd):
                c = self.cls(cmd)
                self.assertIn(c["verdict"], ("escalate", "deny"), c)
                self.assertNotEqual(self.verdict(cmd), "approve")

    def test_missing_cwd_never_auto(self):
        c = uncovered.classify(self.pol, "builder", "tee x", self.ctx, None)
        self.assertNotEqual(c["verdict"], "auto")


class HandleLogTest(Base):
    def handle(self, cmd, audit):
        h = FakeHerdr(CODEX_SCREEN.format(cmd=cmd))
        res = approvals.handle(self.pol, "builder", "codex", "i7-codex-builder", self.ctx, self.wt, h, audit,
                               now="2026-12-05T01:02:03Z")
        return res, h.keys()

    def test_auto_allow_sends_y_and_appends_to_box_log(self):
        audit = os.path.join(self.box, "approvals-7.jsonl")
        with open(audit, "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": "t0", "action": "approved", "verdict": "allow"}) + "\n")
        res, keys = self.handle("chmod +x scripts/run.sh", audit)
        self.assertEqual(res["action"], "approved")
        self.assertEqual(keys, [("p9", "y")])
        res2, keys2 = self.handle("sudo ls", audit)
        self.assertEqual((res2["action"], keys2), ("escalate", []))
        with open(audit, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(len(rows), 3)
        self.assertEqual((rows[1]["verdict"], rows[1]["class"], rows[1]["rule"]), ("auto", "auto", "local"))
        self.assertEqual((rows[2]["class"], rows[2]["rule"]), ("major", "system"))

    def test_final_handoff_summary_lists_auto_decisions(self):
        audit = os.path.join(self.box, "approvals-7.jsonl")
        for cmd in ("chmod +x a.sh", "chmod +x b.sh", "git rebase origin/agent", "npm publish"):
            self.handle(cmd, audit)
        s = approvals.audit_section(audit)
        self.assertTrue(s.startswith("## 核准紀錄"))
        self.assertIn("自動判定：自動放行 2、拒絕 1、上報 1", s)
        self.assertIn("local", s)
        self.assertIn("history_rewrite", s)
        self.assertIn("spend_credentials", s)


class WiringTest(unittest.TestCase):
    def test_approve_cmd_passes_repo(self):
        import test_lead_run
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        r, _, _ = test_lead_run.make(tmp)
        self.assertIn(f"--repo {r.repo}", r.approve_cmd("i7-codex-builder", "codex", "coding"))

    def test_cli_accepts_repo(self):
        import io
        from contextlib import redirect_stdout
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        out = io.StringIO()
        with redirect_stdout(out):
            rc = approvals.main(["handle", "--agent", "i7-codex-builder", "--kind", "codex", "--role", "builder",
                                 "--worktree", tmp, "--ws", tmp, "--box", tmp, "--cwd", tmp, "--repo", REPO,
                                 "--audit-file", os.path.join(tmp, "a.jsonl")],
                                herdr=FakeHerdr(CODEX_SCREEN.format(cmd=TOK + "gh pr comment 1 -R x/y --body-file z.md")))
        self.assertEqual(rc, 3, out.getvalue())


if __name__ == "__main__":
    unittest.main()
