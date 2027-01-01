import json
import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import isolation  # noqa: E402
import preflight  # noqa: E402

_SETTINGS = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
_SETTINGS.write(json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"command": "python3 -I x/hooks/gh_explicit_account.py"}]}]}}))
_SETTINGS.close()
preflight.DEFAULT_SETTINGS = (_SETTINGS.name,)
SETTINGS = [_SETTINGS.name]
isolation.on_run_end(os.unlink, _SETTINGS.name)
from fake_pane import FakePanes  # noqa: E402

CFG = {
    "roles": {"coding": "codex", "review": "claude", "research": "agy"},
    "forge": {"type": "github", "host": "github.com", "repo": "o/r",
              "accounts": {"admin": "a1", "builder": "a2"}},
}
MACHINE = {"label": "Win", "ssh_target": "u@h", "ssh_key": "/k"}

USER_IDS = {"a1": 101, "a2": 102, "a3": 103, "outsider": 200}
NOT_FOUND = (1, json.dumps({"message": "Not Found", "status": "404"}), "gh: Not Found (HTTP 404)")


def api_path(args):
    return next((a for a in args if "/" in a), "").lstrip("/").split("?")[0]


def fake_accounts(args, teams, org_admins, hidden_admins):
    parts = api_path(args).split("/")
    infos = [{"id": tid, "slug": slug, "name": slug} for tid, (slug, _) in teams.items()]

    def ok(data):
        return 0, json.dumps([data] if "--slurp" in args else data), ""

    if parts in (["orgs", "o", "teams"], ["repos", "o", "r", "teams"]):
        return ok(infos)
    if parts[:3] == ["orgs", "o", "teams"]:
        key, rest = parts[3], parts[4:]
    elif parts[0] == "teams":
        key, rest = parts[1], parts[2:]
    elif parts[0] == "organizations" and parts[2:3] == ["team"]:
        key, rest = parts[3], parts[4:]
    else:
        key, rest = None, None
    if key is not None:
        found = [(info, teams[info["id"]][1]) for info in infos if key in (info["slug"], str(info["id"]))]
        if not found:
            return NOT_FOUND
        info, members = found[0]
        if not rest:
            return ok(info)
        if rest == ["members"]:
            return ok([{"login": m, "id": USER_IDS[m.lower()]} for m in members])
        if rest[0] in ("members", "memberships") and rest[1].lower() in {m.lower() for m in members}:
            return ok({"state": "active", "role": "member"}) if rest[0] == "memberships" else (0, "", "")
        return NOT_FOUND
    if parts[0] in ("user", "users") and len(parts) == 2:
        hit = [(u, i) for u, i in USER_IDS.items() if parts[1].lower() in (u, str(i))]
        return ok({"login": hit[0][0], "id": hit[0][1]}) if hit else NOT_FOUND
    if parts[:3] == ["orgs", "o", "memberships"] and hidden_admins:
        return 1, "", "gh: You must be a member of o to see membership information (HTTP 403)"
    if parts == ["user", "memberships", "orgs", "o"] and not hidden_admins:
        return ok({"state": "active", "role": "admin" if "a1" in org_admins else "member"})
    if parts[:3] == ["orgs", "o", "members"] and len(parts) == 4 and not hidden_admins:
        return (0, "", "") if parts[3].lower() in USER_IDS else NOT_FOUND
    if parts[:3] == ["orgs", "o", "memberships"] and parts[3].lower() in USER_IDS:
        return ok({"state": "active", "role": "admin" if parts[3].lower() in org_admins else "member"})
    if parts == ["orgs", "o", "members"]:
        return ok([{"login": u, "id": USER_IDS[u]} for u in org_admins if u not in hidden_admins])
    return NOT_FOUND if parts[0] in ("orgs", "organizations", "user", "users", "teams") else None


def fake_run(fail=(), machines=None, perms=None, rulesets=None, scopes="repo, read:org",
             remote_perms=None, calls=None, remote_logged_out=(), panes=None, remote_status="",
             teams=None, org_admins=("a1",), hidden_admins=()):
    perms = {"a1": "ADMIN", "a2": "WRITE", "a3": "TRIAGE", **(perms or {})}
    rulesets = [] if rulesets is None else rulesets
    rperms = {**perms, **(remote_perms or {})}
    fake_panes = panes if panes is not None else FakePanes(
        lambda a, acct: gh(a, acct, rperms), logged_out=remote_logged_out, status=remote_status)

    def gh(args, acct, pm):
        if args[:2] == ["repo", "view"] and "isFork" in args[-1]:
            return 1, "", "not found"
        if args[:2] == ["repo", "view"] and "defaultBranchRef" in args:
            return 0, "main", ""
        if args[:2] == ["repo", "view"]:
            return 0, json.dumps({"viewerPermission": pm.get(acct, "READ")}), ""
        if args[:1] == ["api"] and args[1:2] != ["-i"]:
            found = fake_accounts(args, teams or {}, org_admins, hidden_admins)
            if found is not None:
                return found
            if args[1].endswith("/rulesets"):
                return (0, json.dumps([{"id": r["id"]} for r in rulesets]), "") if rulesets is not False else (1, "", "403")
            if "/rulesets/" in args[1]:
                rid = int(args[1].rsplit("/", 1)[1])
                return 0, json.dumps(next(r for r in rulesets if r["id"] == rid)), ""
            if args[1].endswith("/rules/branches/main"):
                return 0, json.dumps([{"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge"]}},
                                      {"type": "non_fast_forward"},
                                      {"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}]), ""
            return 0, json.dumps({"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}), ""
        if args[0] == "api":
            head = "HTTP/2.0 200 OK\r\n" + (f"X-Oauth-Scopes: {scopes}\r\n" if scopes is not None else "")
            return 0, head + "\r\n{}", ""
        return 0, "ok", ""

    def run(cmd, timeout=15, env=None):
        if calls is not None:
            calls.append((cmd, env))
        line = " ".join(cmd)
        if any(f in line for f in fail):
            return 1, "", "boom"
        if cmd[:3] == ["herdr", "machine", "list"]:
            return 0, json.dumps(machines if machines is not None else []), ""
        if cmd[:3] == ["gh", "auth", "token"]:
            return 0, "tok-" + cmd[4], ""
        if cmd[0] == "gh" and (cmd[1:3] == ["repo", "view"] or cmd[1:2] == ["api"]):
            acct = (env or {}).get("GH_TOKEN", "tok-a1")[4:]
            return gh(cmd[1:], acct, perms)
        if cmd[:2] == ["herdr", "--machine"] and cmd[3:4] == ["pane"]:
            return fake_panes.handle(cmd)
        return 0, "ok", ""
    return run


def names(rows, ok):
    return [r[1] for r in rows if r[0] is ok]


class PreflightTest(unittest.TestCase):
    def test_warns_only_when_workspace_contains_removed_worktree_dir(self):
        with tempfile.TemporaryDirectory() as ws:
            for extra in ({}, {"worktree_dir": ".worktree"}, {"worktree_dir": ""}):
                with self.subTest(extra=extra):
                    cfg = dict(CFG, workspace={"ws_dir": ws, **extra})
                    rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(),
                                             which=W, scan_root=ws)
                    mentions = [(ok, f"{name} {detail}") for ok, name, detail, _ in rows
                                if "worktree_dir" in f"{name} {detail}"]
                    if "worktree_dir" not in extra:
                        self.assertFalse(mentions)
                        continue
                    self.assertTrue(mentions, "缺少 worktree_dir 警告列")
                    for ok, message in mentions:
                        self.assertTrue(ok, message)
                        self.assertRegex(message, "⚠|警告")
                        self.assertIn("已不再生效", message)
                        self.assertIn("worktree-tools/README.md", message)

    def test_warns_about_removed_worktree_dir_without_ws_dir(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = dict(CFG, workspace={"worktree_dir": ".worktree"})
            rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(),
                                     which=W, scan_root=root)
        mentions = [(ok, f"{name} {detail}") for ok, name, detail, _ in rows
                    if "worktree_dir" in f"{name} {detail}"]
        self.assertTrue(mentions, "未設定 ws_dir 時缺少 worktree_dir 警告列")
        for ok, message in mentions:
            self.assertTrue(ok, message)
            self.assertRegex(message, "⚠|警告")
            self.assertIn("已不再生效", message)
            self.assertIn("worktree-tools/README.md", message)

    def test_global_skill_lists_precedence_and_removal(self):
        skill = "~/.claude/skills/tdd-workflow"
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, skill[2:]))
            with mock.patch.dict(os.environ, {"HOME": home, "CLAUDE_CONFIG_DIR": ""}):
                rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(), which=lambda cli: "/bin/" + cli)

        (ok, _, detail, fix), = [row for row in rows if not row[0]]
        self.assertFalse(ok)
        self.assertIn(skill, detail)
        self.assertIn("蓋過 repo", detail)
        self.assertIn(f"rm -r {skill}", fix)

    def test_global_skill_removal_keeps_config_dir_with_spaces_as_one_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            config_dir = os.path.join(tmp, "cfg dir")
            skill = os.path.join(config_dir, "skills", "tdd-workflow")
            os.makedirs(home)
            os.makedirs(skill)
            with mock.patch.dict(os.environ, {"HOME": home, "CLAUDE_CONFIG_DIR": config_dir}):
                rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(), which=lambda cli: "/bin/" + cli)

        (_, _, detail, fix), = [row for row in rows if not row[0]]
        self.assertIn(skill, detail)
        _, command_start, command_path = fix.partition("rm -r ")
        self.assertEqual(command_start, "rm -r ")
        self.assertEqual(shlex.split(command_start + command_path), ["rm", "-r", skill])

    def test_global_skill_removal_keeps_tilde_unquoted_for_config_dir_with_spaces_under_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            config_dir = os.path.join(home, "cfg dir")
            os.makedirs(os.path.join(config_dir, "skills", "tdd-workflow"))
            with mock.patch.dict(os.environ, {"HOME": home, "CLAUDE_CONFIG_DIR": config_dir}):
                rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(), which=lambda cli: "/bin/" + cli)

        (_, _, _, fix), = [row for row in rows if not row[0]]
        self.assertIn("rm -r ~/", fix)
        _, _, after = fix.partition("rm -r ")
        self.assertEqual(shlex.split(after)[0], "~/cfg dir/skills/tdd-workflow")

    def test_all_pass_local(self):
        rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(), which=lambda c: "/bin/" + c)
        self.assertEqual(names(rows, False), [])
        self.assertIn("gh 帳號 admin=a1", names(rows, True))

    def test_missing_herdr_reports_fix(self):
        rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(), which=lambda c: None if c == "herdr" else "/bin/" + c)
        bad = [r for r in rows if not r[0] and r[1] == "herdr 已安裝"]
        self.assertEqual(len(bad), 1)
        self.assertTrue(bad[0][3])

    def test_only_needed_agent_clis_checked(self):
        rows = preflight.collect({"roles": {"coding": "codex"}}, settings_files=SETTINGS, run=fake_run(), which=lambda c: "/bin/" + c)
        agents = {r[1] for r in rows if r[1].startswith("agent CLI")}
        self.assertEqual(agents, {"agent CLI：claude", "agent CLI：codex"})

    def test_missing_gh_account_fails_only_that_account(self):
        rows = preflight.collect(CFG, settings_files=SETTINGS, run=fake_run(fail=["--user a2"]), which=lambda c: "/bin/" + c)
        self.assertEqual(names(rows, False), ["gh 帳號 builder=a2"])

    def test_gitlab_not_implemented(self):
        cfg = {"forge": {"type": "gitlab"}}
        rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(), which=lambda c: "/bin/" + c)
        self.assertIn("forge：gitlab", names(rows, False))

    def test_remote_machine_not_saved(self):
        cfg = dict(CFG, machine=MACHINE)
        rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(machines=[]), which=lambda c: "/bin/" + c)
        self.assertIn("herdr machine：Win", names(rows, False))

    def test_remote_all_pass(self):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        try:
            rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(machines=saved), which=lambda c: "/bin/" + c)
        finally:
            os.path.exists = orig
        self.assertEqual(names(rows, False), [])
        self.assertIn("SSH 免密碼登入", names(rows, True))

    def test_ssh_login_failure_has_fix(self):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        rows = preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(machines=saved, fail=["echo ok"]), which=lambda c: "/bin/" + c)
        bad = [r for r in rows if r[1] == "SSH 免密碼登入"]
        self.assertFalse(bad[0][0])
        self.assertIn("authorized_keys", bad[0][3])

    def _remote(self, fail=(), **kw):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        try:
            return preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(machines=saved, fail=fail, **kw),
                                     which=lambda c: "/bin/" + c, sleep=lambda s: None)
        finally:
            os.path.exists = orig

    def test_remote_gh_accounts_logged_in(self):
        rows = self._remote()
        self.assertIn("遠端 gh 帳號 admin=a1", names(rows, True))
        self.assertIn("遠端 gh 帳號 builder=a2", names(rows, True))

    def test_remote_gh_account_missing_has_fix(self):
        rows = self._remote(remote_logged_out=["a2"])
        bad = [r for r in rows if not r[0]]
        self.assertEqual([r[1] for r in bad], ["遠端 gh 帳號 builder=a2"])
        self.assertIn("gh auth login", bad[0][3])

    def test_remote_gh_check_does_not_leak_token(self):
        for r in self._remote():
            if r[1].startswith("遠端 gh 帳號"):
                self.assertEqual(r[2], "")

    def test_preflight_never_mutates(self):
        seen = []

        def run(cmd, timeout=15, env=None):
            seen.append(cmd)
            return 0, "[]", ""
        preflight.collect(dict(CFG, machine=MACHINE), settings_files=SETTINGS, run=run, which=lambda c: "/bin/" + c)
        forbidden = {"add", "remove", "enable", "disable", "reconnect", "login", "switch", "start", "run", "prompt"}
        for cmd in seen:
            self.assertFalse(forbidden & set(cmd[1:3]), cmd)


W = lambda c: "/bin/" + c  # noqa: E731


class PermissionTest(unittest.TestCase):
    def _local(self, cfg=CFG, **kw):
        return preflight.collect(cfg, settings_files=SETTINGS, run=fake_run(**kw), which=W)

    def _remote(self, cfg=CFG, **kw):
        cfg = dict(cfg, machine=MACHINE)
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        try:
            return preflight.collect(
                cfg, settings_files=SETTINGS, run=fake_run(machines=[{"label": "Win", "enabled": True}], **kw), which=W, sleep=lambda s: None)
        finally:
            os.path.exists = orig

    def test_default_permissions_pass(self):
        rows = self._local()
        self.assertEqual(names(rows, False), [])
        self.assertIn("權限 admin=a1", names(rows, True))
        self.assertIn("權限 builder=a2", names(rows, True))

    def test_admin_below_maintain_fails_with_fix(self):
        rows = self._local(perms={"a1": "WRITE"})
        bad = [r for r in rows if not r[0]]
        self.assertEqual([r[1] for r in bad], ["權限 admin=a1"])
        self.assertIn("WRITE", bad[0][2])
        self.assertIn("collaborator", bad[0][3])

    def test_min_permission_override(self):
        cfg = {"forge": dict(CFG["forge"], min_permission={"admin": "ADMIN"})}
        self.assertEqual(names(self._local(cfg, perms={"a1": "ADMIN"}), False), [])
        self.assertIn("權限 admin=a1", names(self._local(cfg, perms={"a1": "MAINTAIN"}), False))

    def test_supervisor_default_triage_and_override(self):
        f = dict(CFG["forge"], accounts={"admin": "a1", "supervisor": "a3", "reviewer": "a2"})
        self.assertEqual(names(self._local({"forge": f}), False), [])
        self.assertIn("權限 supervisor=a3", names(self._local({"forge": f}, perms={"a3": "READ"}), False))
        f2 = dict(f, min_permission={"supervisor": "READ"})
        self.assertEqual(names(self._local({"forge": f2}, perms={"a3": "READ"}), False), [])

    def test_lead_default_requires_write(self):
        f = dict(CFG["forge"], accounts={"admin": "a1", "lead": "a4"})
        self.assertEqual(names(self._local({"forge": f}, perms={"a4": "WRITE"}), False), [])
        self.assertIn("權限 lead=a4", names(self._local({"forge": f}, perms={"a4": "TRIAGE"}), False))

    def test_lead_separation_rows(self):
        f = dict(CFG["forge"], accounts={"admin": "a1", "lead": "b1", "builder": "b1"})
        self.assertIn("帳號分離：builder≠lead", names(self._local({"forge": f}), False))

    def test_builder_default_requires_write(self):
        rows = self._local(perms={"a2": "READ"})
        bad = [r for r in rows if not r[0]]
        self.assertEqual([r[1] for r in bad], ["權限 builder=a2"])
        self.assertIn("WRITE", bad[0][2])
        self.assertIn("collaborator", bad[0][3])

    def test_triage_roles_default(self):
        f = dict(CFG["forge"], accounts={"admin": "a1", "supervisor": "a3", "builder": "a2",
                                         "reviewer": "r1", "tester": "t1", "researcher": "s1"})
        perms = {"r1": "TRIAGE", "t1": "TRIAGE", "s1": "TRIAGE"}
        self.assertEqual(names(self._local({"forge": f}, perms=perms), False), ["權限 tester=t1"])
        writer = self._local({"forge": f}, perms=dict(perms, t1="WRITE"))
        self.assertEqual(names(writer, False), [])
        self.assertIn("權限 tester=t1", names(self._local({"forge": f}, perms=dict(perms, t1="READ")), False))
        f = dict(f, full_suite_ci_check="full-suite")
        self.assertEqual(names(self._local({"forge": f}, perms=perms), False), [])
        low = self._local({"forge": f}, perms=dict(perms, t1="READ"))
        self.assertIn("權限 tester=t1", names(low, False))

    def test_no_fork_check_anywhere(self):
        rows = self._local(perms={"a2": "WRITE"})
        self.assertFalse([r for r in rows if "fork" in r[1].lower() or "fork" in r[3].lower()])
        self.assertEqual(names(rows, False), [])

    def test_agent_account_must_not_be_admin(self):
        rows = self._local(perms={"a2": "ADMIN"})
        bad = [r for r in rows if not r[0]]
        self.assertEqual([r[1] for r in bad], ["最小權限 builder=a2"])
        self.assertIn("admin", bad[0][3])

    def test_admin_account_may_be_admin(self):
        rows = self._local()
        self.assertNotIn("最小權限 admin=a1", names(rows, False))

    def test_ruleset_bypass_none_is_ok(self):
        rows = self._local(rulesets=[{"id": 1, "bypass_actors": []}])
        row = [r for r in rows if r[1] == "ruleset bypass 名單"][0]
        self.assertTrue(row[0])
        self.assertIn("沒有", row[2])

    def test_ruleset_bypass_unresolved_team_identifies_actor_type(self):
        rows = self._local(rulesets=[{"id": 1, "bypass_actors": [{"actor_type": "Team", "actor_id": 9}]}])
        row = [r for r in rows if r[1] == "ruleset bypass 名單"][0]
        self.assertIs(row[0], False)
        self.assertIn("Team", row[2])

    def test_ruleset_bypass_agent_in_team(self):
        team = {"actor_type": "Team", "actor_id": 9, "bypass_mode": "always"}
        calls = []
        rows = self._local(rulesets=[{"id": 1, "bypass_actors": []}, {"id": 2, "bypass_actors": [team]}],
                           teams={9: ("dev", ["A2"])}, calls=calls)
        tokens = {(env or {}).get("GH_TOKEN") for cmd, env in calls if cmd[:2] == ["gh", "api"]
                  and any(part in api_path(cmd) for part in ("rulesets", "teams", "/team/"))}
        self.assertEqual(tokens, {"tok-a1"})
        row = next(r for r in rows if r[1] == "ruleset bypass 名單")
        self.assertIs(row[0], False)
        self.assertRegex(row[2] + row[3], "(?i)a2")
        self.assertNotRegex(row[2], "未確認|無法判定")

    def test_ruleset_bypass_agent_listed_directly(self):
        cfg = {"forge": dict(CFG["forge"], accounts={"admin": "a1", "builder": "a2", "reviewer": "a3"})}
        for actor_id, login in ((102, "a2"), (103, "a3")):
            with self.subTest(login=login):
                actors = [{"actor_type": "User", "actor_id": i, "bypass_mode": "pull_request"} for i in (101, actor_id)]
                rows = self._local(cfg, rulesets=[{"id": 1, "bypass_actors": actors}])
                row = next(r for r in rows if r[1] == "ruleset bypass 名單")
                self.assertIs(row[0], False)
                self.assertIn(login, row[2] + row[3])
                self.assertNotRegex(row[2], "未確認|無法判定")

    def _bypass_report(self, passed, accounts='admin="a1", builder="a2"', **kwargs):
        run = fake_run(**kwargs)

        def command(cmd, **options):
            return subprocess.CompletedProcess(cmd, *run(cmd, env=options.get("env")))

        with tempfile.TemporaryDirectory() as root:
            config = os.path.join(root, "config.toml")
            with open(config, "w", encoding="utf-8") as stream:
                stream.write(f'forge.repo = "o/r"\nforge.accounts = {{{accounts}}}\n')
            for name in ("gh", "gh.exe"):
                path = os.path.join(root, name)
                with open(path, "wb"):
                    pass
                os.chmod(path, 0o700)
            with mock.patch.dict(os.environ, PATH=root), mock.patch("subprocess.run", command), \
                    mock.patch.object(sys, "argv", ["preflight.py", config]), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as output, \
                    self.assertRaises(SystemExit):
                preflight.main()
        lines = output.getvalue().splitlines()
        rows = [line for line in lines if line.startswith(("✓ ", "✗ "))]
        self.assertIn("✓ gh 帳號 builder=a2", [line.rstrip() for line in rows])
        bypass = [line for line in rows if "ruleset bypass 名單" in line]
        self.assertEqual(len(bypass), 1)
        self.assertTrue(bypass[0].startswith("✓ " if passed else "✗ "), bypass)
        count = sum(line.startswith("✓ ") for line in rows)
        self.assertEqual(lines[-1], f"{count}/{len(rows)} 通過")
        index = lines.index(bypass[0])
        return "\n".join(lines[index:index + (1 if passed else 2)])

    def test_ruleset_bypass_agent_through_role_is_not_passed(self):
        for actor in ({"actor_type": "RepositoryRole", "actor_id": 4}, {"actor_type": "OrganizationAdmin", "actor_id": 1}):
            with self.subTest(actor=actor["actor_type"]):
                self._bypass_report(False, rulesets=[{"id": 1, "bypass_actors": [actor]}], org_admins=("a1", "a2"))

    def test_ruleset_bypass_without_agents_passes(self):
        actors = [{"actor_type": "Team", "actor_id": 9}, {"actor_type": "User", "actor_id": 101},
                  {"actor_type": "User", "actor_id": 200}, {"actor_type": "OrganizationAdmin", "actor_id": 1}]
        report = self._bypass_report(True, rulesets=[{"id": 1, "bypass_actors": actors}],
                                     teams={9: ("ops", ["a1", "outsider"])})
        self.assertNotRegex(report, "未確認|無法判定")

    def test_ruleset_bypass_unknown(self):
        team = {"actor_type": "Team", "actor_id": 9}
        for rulesets, fail in (
            (False, ()),
            ([{"id": 1}], ("rulesets/1",)),
            ([{"id": 1}], ()),
            ([{"id": 1, "bypass_actors": [team]}], ("teams/",)),
            ([{"id": 1, "bypass_actors": [{"actor_type": "User", "actor_id": 102}]}], ("api user",)),
            ([{"id": 1, "bypass_actors": [{"actor_type": "OrganizationAdmin", "actor_id": 1}]}], ("orgs/o/",)),
        ):
            with self.subTest(rulesets=rulesets, fail=fail):
                report = self._bypass_report(False, rulesets=rulesets, fail=fail, teams={9: ("dev", ["a2"])})
                self.assertIn("未確認", report)
                self.assertRegex(report, r"gh api|Settings|/rulesets|設定頁")

    def test_ruleset_bypass_without_admin_account_is_unconfirmed(self):
        agent = {"actor_type": "User", "actor_id": 102}
        report = self._bypass_report(False, accounts='builder="a2"', rulesets=[{"id": 1, "bypass_actors": [agent]}])
        self.assertIn("未確認", report)
        self.assertRegex(report, r"gh api|Settings|/rulesets|設定頁")

    def test_ruleset_bypass_hidden_org_admin_is_not_passed(self):
        actor = {"actor_type": "OrganizationAdmin", "actor_id": 1}
        self._bypass_report(False, rulesets=[{"id": 1, "bypass_actors": [actor]}],
                            org_admins=("outsider", "a2"), hidden_admins=("a2",))

    def test_missing_repo_scope_fails(self):
        rows = self._local(scopes="gist")
        self.assertIn("token scope admin=a1", names(rows, False))

    def test_undeterminable_scope_is_not_a_failure(self):
        rows = self._local(scopes=None)
        row = [r for r in rows if r[1] == "token scope admin=a1"][0]
        self.assertTrue(row[0])
        self.assertIn("無法判定", row[2])

    def test_skipped_when_not_logged_in(self):
        rows = self._local(fail=["--user a1"])
        self.assertEqual(names(rows, False), ["gh 帳號 admin=a1"])
        self.assertNotIn("權限 admin=a1", [r[1] for r in rows])

    def test_token_goes_through_env_not_argv(self):
        calls = []
        self._local(calls=calls)
        gh_calls = [(c, e) for c, e in calls if c[:2] == ["gh", "repo"] and "viewerPermission" in c[-1]]
        self.assertTrue(gh_calls)
        for cmd, env in calls:
            self.assertFalse(any("tok-" in a for a in cmd), cmd)
        self.assertTrue(any(e and e.get("GH_TOKEN") == "tok-a1" for _, e in gh_calls))

    def test_remote_permissions_pass(self):
        rows = self._remote()
        self.assertEqual(names(rows, False), [])
        self.assertIn("遠端 權限 admin=a1", names(rows, True))
        self.assertFalse([r for r in rows if "fork" in r[1].lower()])

    def test_remote_permission_insufficient_fails(self):
        rows = self._remote(remote_perms={"a1": "READ"})
        self.assertIn("遠端 權限 admin=a1", names(rows, False))

    def test_remote_not_logged_in_skips_permissions(self):
        rows = self._remote(remote_logged_out=["a1"])
        self.assertNotIn("遠端 權限 admin=a1", [r[1] for r in rows])

    def test_permission_checks_are_read_only(self):
        calls = []
        self._remote(calls=calls)
        for cmd, _ in calls:
            joined = " ".join(cmd)
            for bad in ("repo fork", "issue ", "comment", "create", " -X", "--method", " edit"):
                self.assertNotIn(bad, joined)


class RemotePaneTest(unittest.TestCase):
    def _go(self, **kw):
        panes = FakePanes(lambda a, acct: (0, json.dumps({"viewerPermission": "READ"}), ""),
                          **{k: kw.pop(k) for k in ("logged_out", "split_fail", "never_end", "garble", "status") if k in kw})
        cfg = dict(CFG, machine=MACHINE)
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        calls = []
        try:
            rows = preflight.collect(
                cfg, settings_files=SETTINGS, run=fake_run(machines=[{"label": "Win", "enabled": True}], panes=panes, calls=calls, **kw),
                which=W, sleep=lambda s: None)
        finally:
            os.path.exists = orig
        return rows, panes, calls

    def test_gh_checks_do_not_use_ssh(self):
        _, _, calls = self._go()
        for cmd, _ in calls:
            if cmd[0] == "ssh":
                self.assertNotIn("gh ", " ".join(cmd[1:]).replace("where gh", ""), cmd)

    def test_logged_in_accounts_pass_via_pane(self):
        rows, panes, _ = self._go()
        self.assertIn("遠端 gh 帳號 admin=a1", names(rows, True))
        self.assertIn("遠端 gh 帳號 builder=a2", names(rows, True))
        self.assertTrue(panes.scripts)

    def test_not_logged_in_fails_with_fix(self):
        rows, _, _ = self._go(logged_out=["a2"])
        bad = [r for r in rows if r[1] == "遠端 gh 帳號 builder=a2"]
        self.assertFalse(bad[0][0])
        self.assertIn("gh auth login", bad[0][3])

    def test_temp_pane_is_closed(self):
        _, panes, _ = self._go()
        self.assertEqual(len(panes.opened), 1)
        self.assertEqual(panes.closed, panes.opened)

    def test_temp_pane_closed_even_when_output_never_ends(self):
        rows, panes, _ = self._go(never_end=True)
        self.assertEqual(panes.closed, panes.opened)
        bad = [r for r in rows if r[1].startswith("遠端 gh 帳號") and not r[0]]
        self.assertTrue(bad)
        self.assertIn("逾時", bad[0][2])

    def test_garbled_output_is_reported_not_crash(self):
        rows, panes, _ = self._go(garble=True)
        self.assertEqual(panes.closed, panes.opened)
        self.assertTrue([r for r in rows if r[1].startswith("遠端 gh 帳號") and not r[0]])

    def test_pane_split_failure_reports_one_row_and_skips_gh_checks(self):
        rows, panes, _ = self._go(split_fail=True)
        bad = [r for r in rows if r[1] == "遠端 gh 檢查（herdr pane）"]
        self.assertEqual(len(bad), 1)
        self.assertFalse(bad[0][0])
        self.assertIn("reconnect", bad[0][3])
        self.assertFalse([r for r in rows if r[1].startswith("遠端 gh 帳號")])

    def test_echoed_command_is_not_mistaken_for_output(self):
        rows, panes, _ = self._go()
        self.assertTrue(any("'<<'+'E:" in s for s in panes.scripts))
        self.assertTrue(all(r[0] for r in rows if r[1].startswith("遠端 gh 帳號")))

    def test_token_never_printed_or_in_argv(self):
        rows, panes, calls = self._go()
        for s in panes.scripts:
            self.assertIn("Remove-Item Env:GH_TOKEN", s) if "$env:GH_TOKEN=$t" in s else None
            self.assertNotIn("Write-Output $t", s)
            self.assertNotIn("echo $t", s)
        for r in rows:
            if r[1].startswith("遠端 gh 帳號"):
                self.assertEqual(r[2], "")

    def test_missing_token_never_falls_back_to_active_account(self):
        _, panes, _ = self._go()
        for s in panes.scripts:
            if "gh auth status" not in s and "$env:GH_TOKEN=$t" in s:
                self.assertIn("if ($t)", s)

    def test_args_are_single_quoted_for_powershell(self):
        _, panes, _ = self._go()
        joined = " ".join(panes.scripts)
        self.assertIn("'viewerPermission'", joined)


class SeparationPreflightTest(unittest.TestCase):
    def _rows(self, accounts, separation=None):
        forge = dict(CFG["forge"], accounts=accounts)
        if separation is not None:
            forge["separation"] = separation
        return preflight.collect(dict(CFG, forge=forge), settings_files=SETTINGS, run=fake_run(), which=lambda c: "/bin/" + c)

    def test_distinct_accounts_pass_separation(self):
        rows = self._rows({"admin": "a1", "supervisor": "s1", "builder": "b1", "reviewer": "r1"})
        sep = [r for r in rows if r[1].startswith("帳號分離")]
        self.assertTrue(sep)
        self.assertTrue(all(r[0] for r in sep))

    def test_builder_equals_reviewer_fails_with_fix(self):
        rows = self._rows({"admin": "a1", "supervisor": "s1", "builder": "b1", "reviewer": "b1"})
        bad = [r for r in rows if r[1].startswith("帳號分離") and not r[0]]
        self.assertEqual(len(bad), 1)
        self.assertIn("builder", bad[0][1])
        self.assertIn("reviewer", bad[0][1])
        self.assertIn("b1", bad[0][2] + bad[0][3])

    def test_fallback_equality_reported(self):
        rows = self._rows({"admin": "a1", "supervisor": "b1", "builder": "b1"})
        bad = [r[1] for r in rows if r[1].startswith("帳號分離") and not r[0]]
        self.assertTrue(any("reviewer" in n for n in bad))

    def test_no_new_failure_without_tester(self):
        rows = self._rows({"admin": "a1", "supervisor": "s1", "builder": "b1", "reviewer": "r1"})
        self.assertEqual([n for n in names(rows, False) if n.startswith("帳號分離")], [])


if __name__ == "__main__":
    unittest.main()
