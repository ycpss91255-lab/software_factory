import datetime
import difflib
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tomllib
import uuid

import guided
import init
import init_contract
import init_harness
from init_i18n import tr
import tool_paths
import ws_harness as harness


ALLOWED = ("app", "skills", "hooks", "docs")
MARKER = ".herdr-tracks/init.json"
LOG = ".herdr-tracks/upgrades.jsonl"
GRANT = harness.GRANT


def checked(ws, rel):
    path = ws / rel
    if path == ws or ws not in path.parents or ".." in path.parts:
        raise init.InitError(tr("upgrade.outside", rel=rel))
    current = path
    while current != ws:
        if current.is_symlink():
            raise init.InitError(tr("upgrade.symlink", rel=rel))
        current = current.parent
    init.ensure_outside_git(str(path))
    return path


def category(rel):
    if rel in (harness.CODEX_HOOKS, harness.AGY_HOOKS, harness.CLAUDE_SETTINGS):
        return "hooks"
    if rel == "AGENTS.md":
        return "docs"
    if rel.startswith(".agents/skills/"):
        return "skills"
    if rel.startswith(harness.APP_REL + "/"):
        return "app"
    raise init.InitError(tr("upgrade.scope", rel=rel))


def config_path(config):
    path = Path(config).absolute()
    return path.parent.resolve() / path.name


def source_check(ws, config, grant):
    root = Path(harness.APP_SRC)
    if tool_paths.source_root(str(ws / harness.APP_REL)) != str(root):
        raise init.InitError(tr("upgrade.source"))
    granted = grant.get("config", "sf.toml")
    cfg = checked(ws, granted)
    if "config" not in grant:
        mismatch = config and Path(config).resolve() != cfg
    else:
        mismatch = config is not None and config_path(config) != cfg
    if mismatch:
        raise init.InitError(tr("upgrade.config", name=granted))
    with cfg.open("rb") as stream:
        branch = tomllib.load(stream).get("workspace", {}).get("default_branch", "")

    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", *args], cwd=root.parent,
                              env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                              check=True, capture_output=True, text=True).stdout.strip()

    remote = "origin" in git("remote").splitlines()
    if not branch and remote:
        branch = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    if not branch:
        raise init.InitError(tr("upgrade.missing_branch"))
    ref = ("refs/remotes/origin/" if remote else "refs/heads/") + branch
    try:
        git("check-ref-format", ref)
        git("merge-base", "--is-ancestor", "HEAD", ref)
    except subprocess.CalledProcessError:
        raise init.InitError(tr("upgrade.branch", branch=branch)) from None
    extra = git("ls-files", "--others", "-z", "--", "herdr-tracks", "skills", "worktree-tools")
    if git("status", "--porcelain") or any(
            p and "__pycache__" not in Path(p).parts and not p.endswith(".pyc")
            for p in extra.split("\0")):
        raise init.InitError(tr("upgrade.dirty"))
    return git("rev-parse", "HEAD")


def preview(ws):
    conflicts, _ = harness.inspect(str(ws))
    previous = harness.accepted_files(ws)
    manifest = harness.load_manifest(str(ws))
    accepted = {}
    for rel, kind, want in harness.entries(str(ws)):
        if kind != "file":
            continue
        if rel not in conflicts:
            if rel in previous:
                accepted[rel] = previous[rel]
                continue
            if rel not in harness.HOOK_FILES or not harness.customized(str(ws), rel, manifest):
                continue
        data = harness.file_bytes(ws, rel)
        if data is None:
            raise init.InitError(tr("upgrade.stop", items=rel))
        have = data.decode("utf-8")
        if have == want:
            continue
        hooks = []
        if rel in harness.HOOK_FILES:
            hooks = harness.accepted_hooks(str(ws), rel, want, have, manifest.get(rel))
            if hooks is None:
                raise init.InitError(tr("upgrade.stop", items=rel + " PreToolUse"))
        checked(ws, rel)
        print(rel)
        print("".join(difflib.unified_diff(want.splitlines(True), have.splitlines(True),
                                           "standard/" + rel, "local/" + rel)))
        accepted[rel] = dict(sha256=hashlib.sha256(data).hexdigest(), hooks=hooks)
    return accepted


def plan(ws, home, allowed):
    marker = init.load_marker(str(ws))
    if marker["status"] != "ok":
        raise init.InitError(tr("upgrade.init"))
    pending = list(marker["problems"])
    for item in init_contract.items():
        old = marker["items"].get(item.name, {})
        if old.get("state") != "done" or old.get("version") != item.version:
            pending.append(item.name)
    if pending:
        raise init.InitError(tr("upgrade.pending", items=", ".join(pending)))
    before = (ws / harness.APP_REL / "VERSION").read_text().strip()
    if before != marker["skill_version"] or init.compare_versions(init.skill_version(), before) not in (0, 1):
        raise init.InitError(tr("upgrade.version"))
    skipped = {}
    conflicts, todo = harness.inspect(str(ws), skipped=skipped)
    if not harness.codex_hook_trusted(home, str(ws)) or any(
            rel == harness.CODEX_HOOKS and kind != "record" for rel, kind, _ in todo):
        pending.append(tr("upgrade.trust"))
    pending.extend(conflicts)
    manifest = harness.load_manifest(str(ws))
    changes = []
    for rel, kind, want in todo:
        group = category(rel)
        if group not in allowed:
            pending.append(group + " " + rel)
        if kind == "remove" and rel not in manifest:
            if not any(target.startswith(rel + os.sep) for target, _, _ in todo):
                pending.append(tr("upgrade.unmanaged", rel=rel))
            continue
        checked(ws, rel)
        changes.append((rel, kind, want))
    if pending:
        raise init.InitError(tr("upgrade.stop", items=", ".join(pending)))
    return before, changes, skipped


def snapshot(ws, paths):
    files = {}
    dirs = set()
    for rel in paths:
        path = checked(ws, rel)
        if path.exists():
            files[rel] = [path.read_bytes().decode(), stat.S_IMODE(path.stat().st_mode)]
        else:
            files[rel] = None
            parent = path.parent
            while not parent.exists():
                dirs.add(str(parent.relative_to(ws)))
                parent = parent.parent
    return dict(workspace=str(ws), files=files, dirs=sorted(dirs, reverse=True))


def restore_accepted(ws, old):
    grant = harness.load_grant(str(ws))
    previous = json.loads(old).get("accepted")
    if grant and grant.get("accepted") != previous:
        init._atomic_write(ws / GRANT, json.dumps(dict(grant, accepted=previous)))


def restore(ws, data):
    if data["workspace"] != str(ws):
        raise init.InitError(tr("upgrade.backup"))
    for rel, old in data["files"].items():
        if rel == GRANT:
            restore_accepted(ws, old[0])
            continue
        if rel not in (MARKER, harness.MANIFEST):
            category(rel)
        path = checked(ws, rel)
        if old is None:
            if path.exists():
                path.unlink()
        else:
            init._atomic_write(path, old[0])
            path.chmod(old[1])
    for rel in data["dirs"]:
        path = checked(ws, rel)
        if path.is_dir():
            path.rmdir()
    print(tr("upgrade.restored"))


def install(ws, todo):
    for rel, kind, want in todo:
        path = checked(ws, rel)
        if kind == "remove":
            path.unlink()
        elif kind != "record":
            init._atomic_write(path, want, kind == "app-exec")
    init._atomic_write(ws / harness.MANIFEST, harness.manifest_text(str(ws)))
    record = harness.grant_update(str(ws))
    if record is not None:
        init._atomic_write(ws / GRANT, record)
    marker = json.loads((ws / MARKER).read_text())
    marker["skill_version"] = init.skill_version()
    init._atomic_write(ws / MARKER, harness.json_text(marker))
    if any(harness.inspect(str(ws))):
        raise init.InitError(tr("upgrade.verify"))
    for rel, kind, _ in todo:
        if rel.endswith(".py") and kind != "remove":
            compile((ws / rel).read_bytes(), rel, "exec")


def upgrade(ws, args, record):
    if guided.is_agent():
        raise init.InitError(tr("upgrade.agent"))
    if not record.is_file():
        raise init.InitError(tr("upgrade.missing"))
    grant = json.loads(record.read_text())
    if grant["workspace"] != str(ws):
        raise init.InitError(tr("upgrade.workspace"))
    datetime.date.fromisoformat(grant["date"][:10])
    allowed = grant["allowed"]
    if not isinstance(allowed, list) or not set(allowed) <= set(ALLOWED):
        raise init.InitError(tr("upgrade.invalid"))
    revision = source_check(ws, args.config, grant)
    before, todo, skipped = plan(ws, args.home, allowed)
    if skipped:
        print(init_harness.skip_report(skipped))
    paths = [rel for rel, kind, _ in todo if kind != "record"] + [harness.MANIFEST, MARKER]
    if any(rel in harness.HOOK_FILES for rel in harness.accepted_files(str(ws))):
        paths.append(GRANT)
    data = snapshot(ws, paths)
    log = checked(ws, LOG)
    key = uuid.uuid4().hex
    backup = checked(ws, f".herdr-tracks/upgrade-{key}.json")
    init._atomic_write(backup, json.dumps(data))
    print(tr("upgrade.command"), shlex.join(["python3", "-I", str(Path(init.__file__).resolve()),
                                "--ws", str(ws), "--restore-upgrade", key]))
    event = dict(before=before, after=before, actor="coordinator", mode=tr("upgrade.mode", _lang="zh_TW"),
                 date=init._now(), commit=revision, backup=key, files=[],
                 skipped=[rel for rel in skipped if rel not in paths])
    try:
        install(ws, todo)
        current = snapshot(ws, paths)["files"]
        event.update(after=init.skill_version(), status="ok",
                     files=[p for p in paths if current[p] != data["files"][p]])
        with log.open("a", encoding="utf-8") as stream:
            print(json.dumps(event, ensure_ascii=False), file=stream)
    except Exception:
        restore(ws, data)
        event.update(after=before, status="restored", files=[])
        failure = checked(ws, f".herdr-tracks/upgrade-{key}.failure.json")
        init._atomic_write(failure, harness.json_text(event))
        raise


def run(args):
    ws = Path(args.ws).resolve()
    try:
        if (args.apply and not args.grant_upgrade) or args.yes or args.only or args.base or args.json:
            raise init.InitError(tr("upgrade.options"))
        record = checked(ws, GRANT)
        if args.delegated_upgrade:
            upgrade(ws, args, record)
            return 0
        if guided.is_agent() or not sys.stdin.isatty() or not sys.stdout.isatty():
            raise init.InitError(tr("upgrade.terminal"))
        action = tr("upgrade.grant") if args.grant_upgrade else (
            tr("upgrade.revoke") if args.revoke_upgrade else tr("upgrade.restore"))
        prompt = tr("upgrade.confirm", ws=ws, action=action)
        if args.grant_upgrade:
            path = config_path(args.config) if args.config is not None else ws / "sf.toml"
            config = str(checked(ws, path).relative_to(ws))
            accepted = preview(ws)
            if accepted:
                prompt = tr("harness.keep") + "\n" + "\n".join(accepted) + "\n" + prompt
        if args.apply:
            prompt = tr("upgrade.combined", record=record, allowed=", ".join(ALLOWED)) + "\n" + prompt
            try:
                init.interact_all(str(ws), sys.stdin, sys.stdout, home=args.home, config=args.config,
                                  grant_prompt=prompt, options={"accepted": accepted})
            except OSError as error:
                raise init.InitError(tr("upgrade.install_failed", error=error)) from error
        elif input(prompt).strip() != "yes":
            raise init.InitError(tr("upgrade.cancel"))
        if args.grant_upgrade:
            if init.load_marker(str(ws))["status"] != "ok":
                raise init.InitError(tr("upgrade.init"))
            try:
                if args.apply:
                    accepted = harness.refreshed(str(ws), accepted)
                for rel, item in accepted.items():
                    if rel not in harness.HOOK_FILES and not harness.matches(ws, rel, item):
                        raise init.InitError(tr("upgrade.stop", items=rel))
                grant = dict(workspace=str(ws), date=init._now(), allowed=ALLOWED, config=config,
                             accepted=accepted)
                init._atomic_write(record, json.dumps(grant))
            except OSError as error:
                if args.apply:
                    raise init.InitError(tr("upgrade.grant_failed", error=error)) from error
                raise
        elif args.revoke_upgrade:
            record.unlink(missing_ok=True)
        else:
            key = uuid.UUID(hex=args.restore_upgrade).hex
            restore(ws, json.loads(checked(ws, f".herdr-tracks/upgrade-{key}.json").read_text()))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError,
            EOFError, subprocess.CalledProcessError) as error:
        raise init.InitError(tr("upgrade.failed", error=error)) from error
