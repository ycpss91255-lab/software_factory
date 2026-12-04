"""Built-in init items (#250): trust (reuses trust.py) and issue-pr-templates (reuses init_templates.py).
Other items (memory, labels, hooks, policy files, ...) are plugged in by later issues: write a function in your own module that returns a list of init.Item,
and add it to PROVIDERS in this file (this file is the only loading point); the framework and the command line need no change."""
import json
import os
import subprocess
import sys
import tomllib

import guided
import init
import init_contract
import init_sandbox
import init_sandbox_image
import init_templates
import policy
import trust
import wtlayout

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import body_lint  # noqa: E402


def _targets(ws):
    return [ws, os.path.join(ws, "src")]


def _authorized(ws, path):
    """Scope check for the init role (policy file [trust] init): only ws and ws/src may be trusted."""
    verdict, why = policy.decide_trust(policy.load(), "init", path, {"ws": ws})
    if verdict != "allow":
        raise init.InitError(why)


def _changes(ctx):
    out = []
    for path in _targets(ctx.ws):
        _authorized(ctx.ws, path)
        for k in trust.KINDS:
            if trust.state(k, ctx.home, path, strict=True) == "unknown":
                raise ValueError(f"The {k} settings file cannot be parsed; not modifying it (fix it yourself first)")
        out += trust.plan(ctx.home, path, list(trust.KINDS))
    return out


def trust_check(ctx):
    try:
        ch = _changes(ctx)
    except (ValueError, init.InitError) as e:      # a settings file cannot be parsed or is outside the init role's scope: leave it to the user, do not write
        return init.Status("conflict", f"Cannot determine, or must not be trusted: {e}")
    if not ch:
        return init.Status("done", "ws and src are both trusted (claude, codex, agy)")
    diff = "\n".join(f"{c['file']}: {c['preview'].replace(chr(10), ' / ')}" for c in ch)    # the preview must show the settings file and content that will actually be written
    return init.Status("missing", "; ".join(f"{c['kind']}: {c['path']}" for c in ch), diff)


def trust_apply(ctx):
    trust.apply(ctx.home, _changes(ctx))


TEMPLATES = os.path.abspath(init_templates.DEFAULT_TEMPLATES)
TEMPLATE_BRANCH = init_templates.DEFAULT_BRANCH_NAME


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def _template_wt(ws):
    return wtlayout.new_path(ws, TEMPLATE_BRANCH, issue="init")   # no issue: the first level uses the purpose name init (#238)


def _diffs(files):
    return "\n".join(f["diff"].rstrip("\n") for f in files if f.get("diff"))


def templates_check(ctx):
    """Template file state. If the default branch of src lacks files but the work-branch worktree already has all of them, it counts as done (waiting to be submitted by PR), so a rerun is idempotent."""
    src = os.path.join(ctx.ws, "src")
    if not _is_repo(src):
        return init.Status("conflict", f"{src} does not exist or is not a git repo, so there is nowhere to put the templates (finish the workspace layout first)")
    try:
        files = init_templates.classify(TEMPLATES, src)
        if all(f["status"] == "identical" for f in files):
            return init.Status("done", "src already has all the template files")
        wt = _template_wt(ctx.ws)
        if _is_repo(wt):
            wfiles = init_templates.classify(TEMPLATES, wt)
            if any(f["status"] == "missing" for f in wfiles):
                return init.Status("conflict", f"{wt} exists but lacks template files; handle it yourself (init does not overwrite or rebuild)")
            if any(f["status"] == "differs" for f in wfiles):
                return init.Status("conflict", f"{wt} has files that exist but differ in content; not overwriting; decide yourself whether to merge", _diffs(wfiles))
            return init.Status("done", f"Already written to work branch {TEMPLATE_BRANCH} ({wt}), not yet submitted; submit it by PR, init does not commit or push")
    except (init_templates.InitError, OSError) as e:
        return init.Status("conflict", f"Cannot determine the template state: {e}")
    if any(f["status"] == "missing" for f in files):
        n = sum(f["status"] == "missing" for f in files)
        return init.Status("missing", f"src lacks {n} template files; they will be created in a separate worktree on branch {TEMPLATE_BRANCH}, leaving the default branch untouched", _diffs(files))
    return init.Status("conflict", "src has template files with the same name but different content; not overwriting; decide yourself whether to merge", _diffs(files))


def templates_apply(ctx):
    init_templates.run(os.path.join(ctx.ws, "src"), apply=True,
                       templates=TEMPLATES, base=ctx.options.get("base"))


def core_items():
    return [
        init.Item("trust", init_contract.REQUIRED_ITEMS["trust"], trust_check,
                  "Pre-trust the workspace root and src? (claude, codex and agy then will not stall on a trust prompt the first time they start in the folder)", trust_apply),
        init.Item("issue-pr-templates", init_contract.REQUIRED_ITEMS["issue-pr-templates"], templates_check,
                  "Create the issue forms and PR template on a work branch of src? (no commit, no push; submit them later by PR)", templates_apply,
                  writes_repo=True),
    ]


def _query_account():
    """gh account for read-only queries: taken only from [forge.accounts] admin, then lead, in the config file (env var HERDR_TRACKS_CONFIG, or guided.py --config);
    does not depend on gh's active account (ghscan rule) and never guesses; returns None when there is no config file or account."""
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
    """Read-only gh query (replaceable by tests): returns (exit code, output). Uses only issue list / pr list and changes nothing;
    runs as the account named in the config file (the token goes only into the child process's GH_TOKEN); without an account nothing is queried (exit code 1)."""
    user = _query_account()
    if not user:
        return 1, "No config-file account is available for the read-only query (specify a config file with guided.py --config)"
    try:
        tok = subprocess.run(["gh", "auth", "token", "--user", user], capture_output=True, text=True, timeout=30)
        if tok.returncode != 0 or not tok.stdout.strip():
            return 1, f"Could not get a token for account {user}"
        env = dict(os.environ, GH_TOKEN=tok.stdout.strip(), GH_PROMPT_DISABLED="1")
        p = subprocess.run(["gh", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return p.returncode, p.stdout


def next_number_default(ws):
    """The repo's (<ws>/src) current highest issue/PR number plus one, as a string; any query failure or unparsable output returns None (never guesses).
    Issues and PRs share one numbering, so take the latest entry of each and then the maximum. It is only a default for the user to confirm, not an answer."""
    top = 0
    for kind in ("issue", "pr"):
        rc, out = run_gh([kind, "list", "--state", "all", "--limit", "1", "--json", "number"], os.path.join(ws, "src"))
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
    """Exemption threshold for existing issues (#242): existing issues numbered below it are not subject to the Test seams and format checks.
    The threshold is written to <ws>/.herdr-tracks/settings/issue_lint_since.json only after the user confirms in a TTY; the default is the current highest number plus one, not a hard-coded number."""
    q = guided.Question(
        "issue-lint-since", body_lint.SETTING_KEY,
        "Exemption threshold for existing issues: issues numbered below it are not subject to the Test seams and format checks. What should it be set to?",
        "Enter an integer >= 1. The suggested value is this repo's current highest issue/PR number plus one (issues numbered below it are existing issues; new issues numbered at or above it are checked as usual); "
        "once written, it can only be changed by rerunning init's guided setup; the agent must not change it",
        body_lint.validate_since, default=next_number_default)
    return [guided.question_item("issue-lint-since", init_contract.REQUIRED_ITEMS["issue-lint-since"], [q], "Set the exemption threshold for existing issues? (the Test seams and format checks apply only to issues numbered at or above it; the answer can only be typed by the user in a TTY)")]


PROVIDERS = [core_items, lint_since_items, init_sandbox.sandbox_items, init_sandbox_image.sandbox_image_items]     # each element is a function that takes no arguments and returns a list of init.Item; later issues append here
# Guided questions are plugged in as real items with guided.question_item (currently only issue-lint-since, #242); demo items must not go here
# (the use preflight requires every registered item to be done, so the demo item guided-demo could never complete; it exists only in tests and docs)


def builtin_items():
    return [it for provider in PROVIDERS for it in provider()]
