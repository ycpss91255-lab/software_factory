import datetime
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
import tool_paths
import ws_harness as harness


ALLOWED = ("app", "skills", "hooks", "docs")
MARKER = ".herdr-tracks/init.json"
LOG = ".herdr-tracks/upgrades.jsonl"
GRANT = ".herdr-tracks/upgrade-delegation.json"


def checked(ws, rel):
    path = ws / rel
    if path == ws or ws not in path.parents or ".." in path.parts:
        raise init.InitError(f"超出工作區 {rel}")
    current = path
    while current != ws:
        if current.is_symlink():
            raise init.InitError(f"拒絕符號連結 {rel}")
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
    raise init.InitError(f"不在委託範圍 {rel}")


def source_check(ws, config):
    root = Path(harness.APP_SRC)
    if tool_paths.source_root(str(ws / harness.APP_REL)) != str(root):
        raise init.InitError("來源與已安裝工作區不同")
    cfg = checked(ws, "sf.toml")
    if config and Path(config).resolve() != cfg:
        raise init.InitError("委託限定工作區 sf.toml")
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
        raise init.InitError("找不到整合分支 default_branch")
    ref = ("refs/remotes/origin/" if remote else "refs/heads/") + branch
    try:
        git("check-ref-format", ref)
        git("merge-base", "--is-ancestor", "HEAD", ref)
    except subprocess.CalledProcessError:
        raise init.InitError(f"來源提交不在整合分支 {branch}") from None
    extra = git("ls-files", "--others", "-z", "--", "herdr-tracks", "skills", "worktree-tools")
    if git("status", "--porcelain") or any(
            p and "__pycache__" not in Path(p).parts and not p.endswith(".pyc")
            for p in extra.split("\0")):
        raise init.InitError("來源有未提交的變更")
    return git("rev-parse", "HEAD")


def plan(ws, home, allowed):
    marker = init.load_marker(str(ws))
    if marker["status"] != "ok":
        raise init.InitError("工作區未完成 init")
    pending = list(marker["problems"])
    for item in init_contract.items():
        old = marker["items"].get(item.name, {})
        if old.get("state") != "done" or old.get("version") != item.version:
            pending.append(item.name)
    if pending:
        raise init.InitError("需另外處理 " + ", ".join(pending))
    before = (ws / harness.APP_REL / "VERSION").read_text().strip()
    if before != marker["skill_version"] or init.compare_versions(init.skill_version(), before) not in (0, 1):
        raise init.InitError("init 版本不符或來源版本較舊")
    conflicts, todo = harness.inspect(str(ws))
    if not harness.codex_hook_trusted(home, str(ws)) or any(
            rel == harness.CODEX_HOOKS and kind != "record" for rel, kind, _ in todo):
        pending.append("委託不含 hook 重新信任")
    pending.extend(conflicts)
    manifest = harness.load_manifest(str(ws))
    changes = []
    for rel, kind, want in todo:
        group = category(rel)
        if group not in allowed:
            pending.append(group + " " + rel)
        if kind == "remove" and rel not in manifest:
            if not any(target.startswith(rel + os.sep) for target, _, _ in todo):
                pending.append("未管理的檔案 " + rel)
            continue
        checked(ws, rel)
        changes.append((rel, kind, want))
    if pending:
        raise init.InitError("停止升級 " + ", ".join(pending))
    return before, changes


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


def restore(ws, data):
    if data["workspace"] != str(ws):
        raise init.InitError("備份工作區不符")
    for rel, old in data["files"].items():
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
    print("已還原升級前的檔案")


def install(ws, todo):
    for rel, kind, want in todo:
        path = checked(ws, rel)
        if kind == "remove":
            path.unlink()
        elif kind != "record":
            init._atomic_write(path, want, kind == "app-exec")
    init._atomic_write(ws / harness.MANIFEST, harness.manifest_text(str(ws)))
    marker = json.loads((ws / MARKER).read_text())
    marker["skill_version"] = init.skill_version()
    init._atomic_write(ws / MARKER, harness.json_text(marker))
    if any(harness.inspect(str(ws))):
        raise init.InitError("安裝後檔案不符")
    for rel, kind, _ in todo:
        if rel.endswith(".py") and kind != "remove":
            compile((ws / rel).read_bytes(), rel, "exec")


def upgrade(ws, args, record):
    if guided.is_agent():
        raise init.InitError("下層角色不可執行委託升級")
    if not record.is_file():
        raise init.InitError("沒有委託記錄")
    grant = json.loads(record.read_text())
    if grant["workspace"] != str(ws):
        raise init.InitError("委託工作區不符")
    datetime.date.fromisoformat(grant["date"][:10])
    allowed = grant["allowed"]
    if not isinstance(allowed, list) or not set(allowed) <= set(ALLOWED):
        raise init.InitError("委託項目無效")
    revision = source_check(ws, args.config)
    before, todo = plan(ws, args.home, allowed)
    paths = [rel for rel, kind, _ in todo if kind != "record"] + [harness.MANIFEST, MARKER]
    data = snapshot(ws, paths)
    log = checked(ws, LOG)
    key = uuid.uuid4().hex
    backup = checked(ws, f".herdr-tracks/upgrade-{key}.json")
    init._atomic_write(backup, json.dumps(data))
    print("還原指令", shlex.join(["python3", "-I", str(Path(init.__file__).resolve()),
                                "--ws", str(ws), "--restore-upgrade", key]))
    event = dict(before=before, after=before, actor="coordinator", mode="委託執行",
                 date=init._now(), commit=revision, backup=key, files=[])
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
        if args.apply or args.yes or args.only or args.base or args.json:
            raise init.InitError("委託操作不可混用 init 選項")
        record = checked(ws, GRANT)
        if args.delegated_upgrade:
            upgrade(ws, args, record)
            return 0
        if guided.is_agent() or not sys.stdin.isatty() or not sys.stdout.isatty():
            raise init.InitError("只有終端機使用者可管理委託或還原")
        action = "建立委託（程式、skill、hook 註冊與說明檔，不含重新信任）" if args.grant_upgrade else (
            "撤回委託" if args.revoke_upgrade else "還原升級")
        if input(f"{ws} {action}？輸入 yes 確認 ").strip() != "yes":
            raise init.InitError("未確認")
        if args.grant_upgrade:
            if init.load_marker(str(ws))["status"] != "ok":
                raise init.InitError("工作區未完成 init")
            init._atomic_write(record, json.dumps(dict(workspace=str(ws), date=init._now(), allowed=ALLOWED)))
        elif args.revoke_upgrade:
            record.unlink(missing_ok=True)
        else:
            key = uuid.UUID(hex=args.restore_upgrade).hex
            restore(ws, json.loads(checked(ws, f".herdr-tracks/upgrade-{key}.json").read_text()))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError,
            EOFError, subprocess.CalledProcessError) as error:
        raise init.InitError(f"委託升級失敗 {error}") from error
