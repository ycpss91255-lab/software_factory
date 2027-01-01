import json
from datetime import datetime, timezone
from functools import partial
import os
import subprocess
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import guided  # noqa: E402
import herdr_space  # noqa: E402
import init  # noqa: E402
import init_agents_md  # noqa: E402
import init_contract  # noqa: E402
import init_harness  # noqa: E402
import init_roles  # noqa: E402
import init_sandbox  # noqa: E402
import init_sandbox_image  # noqa: E402
import init_templates  # noqa: E402
import policy  # noqa: E402
import target  # noqa: E402
import trust  # noqa: E402
import ws_harness  # noqa: E402
import body_lint  # noqa: E402
import commit_lint  # noqa: E402
from init_i18n import tr  # noqa: E402


def _targets(ctx):
    if not ctx.consent and "preview_target" in ctx.options:
        return [ctx.ws, os.path.join(ctx.ws, target.validate(ctx.options["preview_target"]))]
    return trust.ws_targets(ctx.ws)


def _authorized(ws, path, repo):
    verdict, why = policy.decide_trust(policy.load(), "init", path, {"ws": ws, "target": repo})
    if verdict != "allow":
        raise init.InitError(why)


def _changes(ctx):
    out = []
    paths = _targets(ctx)
    for path in paths:
        _authorized(ctx.ws, path, paths[1])
        kinds = trust.ws_kinds(ctx.ws, path)
        for k in kinds:
            if trust.state(k, ctx.home, path, strict=True) == "unknown":
                raise ValueError(tr("items.trust_unparsable", kind=k))
        out += trust.plan(ctx.home, path, kinds)
    extra = [r for k in trust.KINDS for r in trust.stray(k, ctx.home, ctx.ws, repo=paths[1])]
    if extra:
        raise ValueError(tr("items.trust_stray", records=", ".join(sorted(set(extra)))))
    return out


def _hook_changes(ctx):
    planned = None
    installing = False
    if ctx.options.get("plan_harness"):
        conflicts, todo = ws_harness.inspect(ctx.ws, accepted=ctx.options.get("accepted"))
        installing = not conflicts
        if installing:
            planned = next((json.loads(want)["hooks"] for rel, kind, want in todo
                            if rel == ws_harness.CODEX_HOOKS and kind in ("file", "update")), None)
    if planned is None and not os.path.isfile(os.path.join(ctx.ws, ws_harness.CODEX_HOOKS)):
        return {}
    source = ws_harness.product_hook_hashes(ctx.ws, installing)
    actual = dict(ws_harness.codex_hook_hashes(ctx.ws, planned))
    state = ws_harness.codex_hook_state(ctx.home)
    remaining = list(source.values())
    changes = {}
    for key, digest in actual.items():
        if digest in remaining:
            remaining.remove(digest)
            if state.get(key, {}).get("trusted_hash") != digest:
                changes[key] = digest
    return changes


def _detail(ctx, ch, hooks):
    lines = [f"{c['kind']}: {c['path']}" for c in ch]
    if hooks:
        state = ws_harness.codex_hook_state(ctx.home)
        for key, digest in hooks.items():
            label = tr("items.hook_changed" if key in state else "items.hook_new")
            lines.append(f"{label} {key} {digest}")
    return "; ".join(lines)


def trust_check(ctx):
    try:
        ch = _changes(ctx)
        hooks = _hook_changes(ctx)
    except (ValueError, init.InitError) as e:
        return init.Status("conflict", tr("items.trust_conflict", error=e))
    if not ch and not hooks:
        return init.Status("done", tr("items.trust_done"), paths=tuple(_targets(ctx)))
    diff = "\n".join(f"{c['file']}: {c['preview'].replace(chr(10), ' / ')}" for c in ch)
    paths = {c["file"] for c in ch}
    if hooks:
        paths.add(os.path.join(ctx.home, ".codex", "config.toml"))
    return init.Status("missing", _detail(ctx, ch, hooks), diff, paths=tuple(sorted(paths)))


def trust_apply(ctx):
    ch = _changes(ctx)
    hooks = _hook_changes(ctx)
    plan = ctx.options.get("approved_plan")
    if plan:
        approved = next(r["detail"] for r in plan["items"] if r["name"] == "trust")
        if approved != _detail(ctx, ch, hooks):
            raise init.InitError(tr("items.trust_changed"))
    backup = trust.backup_dir(ctx.ws)
    trust.apply(ctx.home, ch, backup_dir=backup, backup_writer=partial(ctx.write_text, overwrite=True))
    trust.apply_hooks(ctx.home, hooks, backup, backup_writer=ctx.write_text)


TEMPLATES = os.path.abspath(init_templates.DEFAULT_TEMPLATES)


def _contains_hook(value):
    if isinstance(value, list):
        return any(_contains_hook(v) for v in value)
    if not isinstance(value, dict):
        return False
    command = value.get("command")
    if isinstance(command, str) and any("/hooks/" + name in command.replace("\\", "/")
                                        for name in ws_harness.HOOK_DEPLOYMENTS):
        return True
    return any(_contains_hook(v) for v in value.values())


def target_warnings(ws):
    try:
        repo = target.path(ws)
    except (ValueError, OSError):
        return []
    if not os.path.isdir(repo):
        return []
    paths = []
    for rel in (ws_harness.CLAUDE_SETTINGS, ws_harness.CODEX_HOOKS, ws_harness.AGY_HOOKS):
        try:
            with open(os.path.join(repo, rel), encoding="utf-8") as f:
                if _contains_hook(json.load(f)):
                    paths.append(rel)
        except (OSError, ValueError):
            continue
    try:
        paths.extend(".github/" + f["path"] for f in init_templates.classify(TEMPLATES, repo, {})
                     if f["status"] in ("identical", "upgrade"))
    except (OSError, ValueError):
        pass
    return [tr("init.target_warning", paths=", ".join(paths))] if paths else []


def _diffs(files):
    return "\n".join(f["diff"].rstrip("\n") for f in files if f.get("diff"))


def _template_plan(ctx):
    path = os.path.join(ctx.ws, ".herdr-tracks", "template-hashes.json")
    try:
        with open(path, encoding="utf-8") as f:
            installed = json.load(f)
        if not isinstance(installed, dict):
            raise ValueError(path)
    except FileNotFoundError:
        installed = {}
    files = init_templates.classify(TEMPLATES, ctx.ws, installed)
    hashes = {f["path"]: init_templates.digest(f["content"]) for f in files}
    return files, path, installed, hashes


def templates_check(ctx):
    gh = os.path.join(ctx.ws, ".github")
    try:
        files, path, installed, hashes = _template_plan(ctx)
    except (OSError, ValueError) as e:
        return init.Status("conflict", tr("items.tpl_unknown", error=e))
    if any(f["status"] == "differs" for f in files):
        return init.Status("conflict", tr("items.tpl_differs", gh=gh), _diffs(files))
    paths = tuple(os.path.join(gh, f["path"]) for f in files if f["status"] != "identical") + (path,)
    fingerprints = dict(fingerprint=init.content_fingerprint(hashes),
                        installed_fingerprint=init.content_fingerprint(installed) if installed else "")
    if any(f["status"] == "upgrade" for f in files):
        return init.Status("missing", tr("items.tpl_upgrade", gh=gh), paths=paths, **fingerprints)
    n = sum(f["status"] == "missing" for f in files)
    if n:
        return init.Status("missing", tr("items.tpl_missing", n=n, gh=gh), paths=paths, **fingerprints)
    if installed != hashes:
        return init.Status("missing", tr("items.tpl_record", gh=gh), paths=paths, **fingerprints)
    return init.Status("done", tr("items.tpl_done", gh=gh), **fingerprints)


def templates_apply(ctx):
    files, path, _, hashes = _template_plan(ctx)
    if any(f["status"] == "differs" for f in files):
        return
    for f in files:
        if f["status"] == "identical":
            continue
        ctx.write_text(os.path.join(ctx.ws, ".github", f["path"]), f["content"],
                       overwrite=f["status"] == "upgrade")
    ctx.write_text(path, json.dumps(hashes, indent=2) + "\n", overwrite=True)


def core_items():
    return [
        init.Item("trust", init_contract.REQUIRED_ITEMS["trust"], trust_check,
                  tr("items.trust_question"), trust_apply, interactive_only=True),
        init.Item("issue-pr-templates", init_contract.REQUIRED_ITEMS["issue-pr-templates"], templates_check,
                  tr("items.tpl_question"), templates_apply),
    ]


def _query_account():
    path = os.environ.get("HERDR_TRACKS_CONFIG")
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            acct = (tomllib.load(f).get("forge") or {}).get("accounts") or {}
    except (OSError, ValueError):
        return None
    for role in ("admin", "lead"):
        if isinstance(acct.get(role), str) and acct[role].strip():
            return acct[role].strip()
    return None


def run_gh(args, cwd):
    user = _query_account()
    if not user:
        return 1, tr("items.gh_no_account")
    try:
        tok = subprocess.run(["gh", "auth", "token", "--user", user], capture_output=True, text=True, timeout=30)
        if tok.returncode != 0 or not tok.stdout.strip():
            return 1, tr("items.gh_no_token", user=user)
        env = dict(os.environ, GH_TOKEN=tok.stdout.strip(), GH_PROMPT_DISABLED="1")
        p = subprocess.run(["gh", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return p.returncode, p.stdout


def next_number_default(ws):
    top = 0
    for kind in ("issue", "pr"):
        rc, out = run_gh([kind, "list", "--state", "all", "--limit", "1", "--json", "number"], target.path(ws))
        if rc != 0:
            return None
        try:
            rows = json.loads(out)
            nums = [r["number"] for r in rows]
            if not isinstance(rows, list) or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in nums):
                return None
        except (ValueError, KeyError, TypeError):
            return None
        top = max([top, *nums])
    return str(top + 1)


def lint_since_items():
    q = guided.Question(
        "issue-lint-since", body_lint.SETTING_KEY,
        tr("items.since_prompt"),
        tr("items.since_help"),
        body_lint.validate_since, default=next_number_default)
    return [guided.question_item("issue-lint-since", init_contract.REQUIRED_ITEMS["issue-lint-since"], [q], tr("items.since_question"))]


def _snapshot_path(ctx):
    return os.path.join(ctx.ws, ".herdr-tracks", "settings", "commit_lint_since.json")


def _commit_snapshot_check(ctx):
    path = _snapshot_path(ctx)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return init.Status("missing", path)
    except (OSError, ValueError, RecursionError) as e:
        return init.Status("conflict", str(e))
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        return init.Status("conflict", path)
    tips = data.get("shas")
    if not isinstance(tips, list) or not all(isinstance(t, str) and commit_lint.FULL_SHA.fullmatch(t) for t in tips):
        return init.Status("conflict", path)
    if data["version"] < commit_lint.COMMIT_LINT_SINCE_VERSION:
        return init.Status("missing", path)
    if data["version"] > commit_lint.COMMIT_LINT_SINCE_VERSION:
        return init.Status("conflict", path)
    return init.Status("done", path)


def _decision_path(ctx):
    return os.path.join(ctx.ws, ".herdr-tracks", "settings", "decision_records_since.json")


def _snapshot_check(ctx):
    status = _commit_snapshot_check(ctx)
    if status.state != "done":
        return status
    path = _decision_path(ctx)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        datetime.strptime(data["since"], "%Y-%m-%dT%H:%M:%SZ")
    except FileNotFoundError:
        return init.Status("missing", path)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return init.Status("conflict", path)
    return status


def _snapshot_apply(ctx):
    if _commit_snapshot_check(ctx).state != "done":
        _commit_snapshot_apply(ctx)
    if not os.path.exists(_decision_path(ctx)):
        data = {"since": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        ctx.write_text(_decision_path(ctx), json.dumps(data) + "\n")


def _commit_snapshot_apply(ctx):
    repo = target.path(ctx.ws)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(["git", "ls-remote", "--heads", "origin"], cwd=repo,
                            capture_output=True, text=True, env=env, timeout=30)
    if result.returncode:
        raise init.InitError(result.stderr.strip() or f"git ls-remote: {result.returncode}")
    tips = {line.split("\t", 1)[0] for line in result.stdout.splitlines()}
    if not all(commit_lint.FULL_SHA.fullmatch(t) for t in tips):
        raise init.InitError("git ls-remote: invalid SHA")
    data = {"version": commit_lint.COMMIT_LINT_SINCE_VERSION, "shas": sorted(tips),
            "since": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    ctx.write_text(_snapshot_path(ctx), json.dumps(data) + "\n", overwrite=True)


def commit_lint_since_items():
    return [init.Item("commit-lint-since", init_contract.REQUIRED_ITEMS["commit-lint-since"],
                      _snapshot_check, tr("items.snapshot_question"), _snapshot_apply)]


def _target_prompt(ws):
    found = target.suggest(ws)
    if found:
        return tr("items.target_found", src=os.path.join(ws, found))
    return tr("items.target_prompt_none", ws=ws)


def target_items():
    q = guided.Question(
        "target-repo", target.KEY,
        tr("items.target_prompt"),
        tr("items.target_help"),
        target.validate, default=target.suggest, ws_validate=target.check_repo, ws_prompt=_target_prompt)
    return [guided.question_item("target-repo", init_contract.REQUIRED_ITEMS["target-repo"], [q], tr("items.target_question"))]


def space_name(value):
    value = value.strip()
    if not value or value.startswith("-"):
        raise ValueError(tr("items.space_help"))
    return value


def space_items():
    q = guided.Question("herdr-space", herdr_space.KEY, tr("items.space_prompt"), tr("items.space_help"),
                        space_name, default=os.path.basename)
    code = guided.Question("workspace-code", herdr_space.CODE_KEY, tr("items.code_prompt"), tr("items.code_help"),
                           herdr_space.validate_code, default=herdr_space.default_code)
    return [guided.question_item(item.id, init_contract.REQUIRED_ITEMS[item.id], [item], item.prompt)
            for item in (q, code)]


def _claude_settings(path):
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise init.InitError(f"{path}: JSON {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("statusLine", {}), dict):
        raise init.InitError(tr("items.status_invalid", path=path))
    return data


def _status_plan(ctx):
    path = os.path.join(ctx.ws, ws_harness.CLAUDE_SETTINGS)
    personal = os.path.join(ctx.home, ws_harness.CLAUDE_SETTINGS)
    if os.path.realpath(path) == os.path.realpath(personal):
        raise init.InitError(tr("items.status_same", path=path))
    line = _claude_settings(personal).get("statusLine", {}).copy()
    local = _claude_settings(path)
    override = local.get("statusLine", {})
    seconds = override.get("refreshInterval") or line.get("refreshInterval")
    line.update(override)
    if not seconds or seconds == 86400 or not line.get("command"):
        return init.Status("done"), None
    line["refreshInterval"] = 86400
    local["statusLine"] = line
    detail = tr("items.status_plan", seconds=seconds, path=path)
    return init.Status("missing", detail, paths=(path,)), local


def status_items():
    question = tr("items.status_question")
    refusal = guided.Question("status-line", "status_line", question, question, str)

    def check(ctx):
        state, value = guided._load(ctx.ws, refusal)
        if state == "bad":
            return init.Status("conflict", value)
        if value == "declined":
            return init.Status("done")
        return _status_plan(ctx)[0]

    def apply(ctx):
        status, settings = _status_plan(ctx)
        if settings is not None:
            ctx.write_text(status.paths[0], ws_harness.json_text(settings), overwrite=True)

    return [init.Item("status-line", init_contract.REQUIRED_ITEMS["status-line"], check, question, apply,
                      refusal=(refusal, "declined"))]


PROVIDERS = [core_items, lint_since_items, target_items, space_items, init_harness.harness_items, status_items, init_sandbox.sandbox_items, init_sandbox_image.sandbox_image_items,
             init_agents_md.agents_md_items, init_roles.role_items, commit_lint_since_items]


def builtin_items():
    return [it for provider in PROVIDERS for it in provider()]
