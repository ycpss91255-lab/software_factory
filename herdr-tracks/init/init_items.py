import json
import os
import subprocess
import sys
import tomllib

import guided
import init
import init_agents_md
import init_contract
import init_roles
import init_sandbox
import init_sandbox_image
import init_templates
import policy
import target
import trust
import wtlayout

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import body_lint  # noqa: E402
from init_i18n import tr  # noqa: E402


def _targets(ws):
    return trust.ws_targets(ws)


def _authorized(ws, path):
    verdict, why = policy.decide_trust(policy.load(), "init", path, {"ws": ws})
    if verdict != "allow":
        raise init.InitError(why)


def _changes(ctx):
    out = []
    for path in _targets(ctx.ws):
        _authorized(ctx.ws, path)
        kinds = trust.ws_kinds(ctx.ws, path)
        for k in kinds:
            if trust.state(k, ctx.home, path, strict=True) == "unknown":
                raise ValueError(tr("items.trust_unparsable", kind=k))
        out += trust.plan(ctx.home, path, kinds)
    extra = [r for k in trust.KINDS for r in trust.stray(k, ctx.home, ctx.ws)]
    if extra:
        raise ValueError(tr("items.trust_stray", records=", ".join(sorted(set(extra)))))
    return out


def trust_check(ctx):
    try:
        ch = _changes(ctx)
    except (ValueError, init.InitError) as e:
        return init.Status("conflict", tr("items.trust_conflict", error=e))
    if not ch:
        return init.Status("done", tr("items.trust_done"), paths=tuple(_targets(ctx.ws)))
    diff = "\n".join(f"{c['file']}: {c['preview'].replace(chr(10), ' / ')}" for c in ch)
    return init.Status("missing", "; ".join(f"{c['kind']}: {c['path']}" for c in ch), diff)


def trust_apply(ctx):
    trust.apply(ctx.home, _changes(ctx), backup_dir=trust.backup_dir(ctx.ws))


TEMPLATES = os.path.abspath(init_templates.DEFAULT_TEMPLATES)
TEMPLATE_BRANCH = init_templates.DEFAULT_BRANCH_NAME


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def _template_wt(ws):
    return wtlayout.new_path(ws, TEMPLATE_BRANCH, issue="init")


def _diffs(files):
    return "\n".join(f["diff"].rstrip("\n") for f in files if f.get("diff"))


def templates_check(ctx):
    src = os.path.join(ctx.ws, "src")
    if not _is_repo(src):
        return init.Status("conflict", tr("items.tpl_no_src", src=src))
    try:
        files = init_templates.classify(TEMPLATES, src)
        if all(f["status"] == "identical" for f in files):
            return init.Status("done", tr("items.tpl_done"))
        wt = _template_wt(ctx.ws)
        if _is_repo(wt):
            wfiles = init_templates.classify(TEMPLATES, wt)
            if any(f["status"] == "missing" for f in wfiles):
                return init.Status("conflict", tr("items.tpl_wt_missing", wt=wt))
            if any(f["status"] == "differs" for f in wfiles):
                return init.Status("conflict", tr("items.tpl_wt_differs", wt=wt), _diffs(wfiles))
            return init.Status("done", tr("items.tpl_wt_done", branch=TEMPLATE_BRANCH, wt=wt))
    except (init_templates.InitError, OSError) as e:
        return init.Status("conflict", tr("items.tpl_unknown", error=e))
    if any(f["status"] == "missing" for f in files):
        n = sum(f["status"] == "missing" for f in files)
        return init.Status("missing", tr("items.tpl_missing", n=n, branch=TEMPLATE_BRANCH), _diffs(files))
    return init.Status("conflict", tr("items.tpl_differs"), _diffs(files))


def templates_apply(ctx):
    init_templates.run(os.path.join(ctx.ws, "src"), apply=True,
                       templates=TEMPLATES, base=ctx.options.get("base"))


def core_items():
    return [
        init.Item("trust", init_contract.REQUIRED_ITEMS["trust"], trust_check,
                  tr("items.trust_question"), trust_apply),
        init.Item("issue-pr-templates", init_contract.REQUIRED_ITEMS["issue-pr-templates"], templates_check,
                  tr("items.tpl_question"), templates_apply,
                  writes_repo=True),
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


PROVIDERS = [core_items, lint_since_items, target_items, init_sandbox.sandbox_items, init_sandbox_image.sandbox_image_items,
             init_agents_md.agents_md_items, init_roles.role_items]


def builtin_items():
    return [it for provider in PROVIDERS for it in provider()]
