import os
import sys

import init
import init_contract

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import ws_harness  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "ws-harness"


def _codex_hint(ctx):
    if ws_harness.codex_hook_trusted(ctx.home, ctx.ws):
        return ""
    return " " + tr("harness.codex_hook_trust", command=ws_harness.codex_trust_command(ctx.ws))


def skip_report(skipped):
    if not skipped:
        return ""
    lines = [tr("harness.skipped")]
    for rel, changes in skipped.items():
        lines.extend([rel, *changes])
    return "\n" + "\n".join(lines)


def check(ctx):
    skipped = {}
    try:
        entries = ws_harness.entries(ctx.ws)
        conflicts, todo, diff = ws_harness.inspect(ctx.ws, with_diff=True, ents=entries,
                                                  accepted=ctx.options.get("accepted"), skipped=skipped)
    except OSError as e:
        return init.Status("conflict", tr("harness.unknown", error=e))
    report = skip_report(skipped)
    if conflicts:
        return init.Status("conflict", tr("harness.conflict", paths=", ".join(conflicts)), diff=diff)
    hashes, installed = ws_harness.release_hashes(ctx.ws, entries)
    fingerprints = dict(fingerprint=init.content_fingerprint(hashes),
                        installed_fingerprint=init.content_fingerprint(installed) if installed else "")
    writes = [rel for rel, kind, _ in todo if kind not in ("record", "remove")]
    updates = [rel for rel, kind, _ in todo if kind == "update"]
    removes = [rel for rel, kind, _ in todo if kind == "remove"]
    if writes or removes:
        detail = tr("harness.missing", n=len(writes), ws=ctx.ws)
        if updates:
            detail += " " + tr("harness.update", paths=", ".join(updates))
        if removes:
            detail += " " + tr("harness.remove", paths=", ".join(removes))
        return init.Status("missing", detail + report, paths=(*writes, *removes, ws_harness.MANIFEST), **fingerprints)
    if todo:
        return init.Status("missing", tr("harness.record", ws=ctx.ws) + report, paths=(ws_harness.MANIFEST,), **fingerprints)
    return init.Status("done", tr("harness.done", ws=ctx.ws) + _codex_hint(ctx) + report, **fingerprints)


def _link(ctx, path, dest):
    init.require_consent(ctx.consent)
    root = os.path.realpath(ctx.ws)
    parent = os.path.realpath(os.path.dirname(path))
    if parent != root and not parent.startswith(root.rstrip(os.sep) + os.sep):
        raise init.InitError(tr("init.not_under_ws", path=path, ws=ctx.ws))
    init.ensure_outside_git(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.symlink(dest, path)


def _remove(ctx, path):
    init.require_consent(ctx.consent)
    app = os.path.realpath(ws_harness.app_dir(ctx.ws))
    parent = os.path.realpath(os.path.dirname(path))
    if parent != app and not parent.startswith(app + os.sep):
        raise init.InitError(tr("init.not_under_ws", path=path, ws=ctx.ws))
    os.remove(path)


def apply(ctx):
    accepted = ctx.options.get("accepted")
    conflicts, todo = ws_harness.inspect(ctx.ws, accepted=accepted)
    if conflicts:
        raise init.InitError(tr("harness.conflict", paths=", ".join(conflicts)))
    for rel, kind, want in todo:
        path = os.path.join(ctx.ws, rel)
        if kind == "link":
            _link(ctx, path, want)
        elif kind == "remove":
            _remove(ctx, path)
        elif kind != "record":
            ctx.write_text(path, want, overwrite=kind in (*ws_harness.APP_KINDS, "update"), executable=kind == "app-exec")
    ctx.write_text(os.path.join(ctx.ws, ws_harness.MANIFEST), ws_harness.manifest_text(ctx.ws, accepted),
                   overwrite=True)
    record = ws_harness.grant_update(ctx.ws) if accepted is None else None
    if record is not None:
        ctx.write_text(os.path.join(ctx.ws, ws_harness.GRANT), record, overwrite=True)


def harness_items():
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check, tr("harness.question"), apply)]
