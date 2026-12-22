import json
import os
import re
import secrets
import shutil
import sys
import tempfile

import dockerenv
import sandbox_image
import tool_paths
from init_i18n import tr

ALLOWED_KEYS = ("enabled", "base_image", "extra_packages")
MAX_PACKAGES = 64
DENIED_PACKAGES = ("docker", "docker.io", "docker-ce", "docker-ce-cli", "docker-cli", "podman", "openssh", "openssh-client", "ssh")
IMAGE_RX = re.compile(r"^[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)*(?::[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?"
                      r"(?:@sha256:[0-9a-f]{64})?$")
SANDBOX_BLOCKED_EXIT = 7
CHECK_NAMES = ("devel-dockerfile", "docker", "rootless", "image-libc", "path-consistency", "agent-image")
PACKAGE_RX = re.compile(r"^[a-z0-9][a-z0-9+._-]*(?:=[A-Za-z0-9.+:~_-]+)?$")


def load_config(cfg):
    sec = (cfg or {}).get("sandbox", {})
    if not isinstance(sec, dict):
        raise ValueError(tr("sandbox.not_table"))
    unknown = sorted(k for k in sec if k not in ALLOWED_KEYS)
    if unknown:
        raise ValueError(tr("sandbox.unknown_keys", keys=', '.join(map(str, unknown)), allowed=', '.join(ALLOWED_KEYS)))
    enabled = sec.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(tr("sandbox.bad_enabled", value=enabled))
    image = sec.get("base_image", "")
    if not isinstance(image, str):
        raise ValueError(tr("sandbox.image_not_str", value=image))
    if not image.strip():
        image = ""
    if enabled and not image:
        raise ValueError(tr("sandbox.image_required"))
    if image and not IMAGE_RX.fullmatch(image):
        raise ValueError(tr("sandbox.bad_image", value=image))
    pk = sec.get("extra_packages", [])
    if not isinstance(pk, list) or any(not isinstance(p, str) for p in pk):
        raise ValueError(tr("sandbox.packages_not_list"))
    if len(pk) > MAX_PACKAGES:
        raise ValueError(tr("sandbox.too_many_packages", n=MAX_PACKAGES))
    for p in pk:
        if not PACKAGE_RX.fullmatch(p):
            raise ValueError(tr("sandbox.bad_package", value=p))
        if p.split("=", 1)[0] in DENIED_PACKAGES:
            raise ValueError(tr("sandbox.denied_package", name=p.split('=', 1)[0]))
    return {"enabled": enabled, "base_image": image, "extra_packages": tuple(pk)}


CONSENT_KEY = "sandbox_rootless_consent"
PHRASE = "agree-non-rootless"
PREFIX = "non-rootless:"
VALUE_RX = re.compile(r"non-rootless:[0-9a-f]{16}")
MAX_RECORD_BYTES = 4096


def consent_path(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", CONSENT_KEY + ".json")


def consent_value(info, env=None):
    return PREFIX + dockerenv.fingerprint(info, env)


def read_consent(ws):
    path = consent_path(ws)
    if not os.path.lexists(path):
        return "absent", tr("sandbox.rec_absent"), None
    root = os.path.abspath(ws)
    for part in (os.path.join(root, ".herdr-tracks"), os.path.dirname(path), path):
        if os.path.islink(part):
            return "bad", tr("sandbox.rec_symlink", path=part), None
    if not os.path.isfile(path):
        return "bad", tr("sandbox.rec_not_file"), None
    try:
        if os.path.getsize(path) > MAX_RECORD_BYTES:
            return "bad", tr("sandbox.rec_too_large"), None
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return "bad", tr("sandbox.rec_unreadable", error=type(e).__name__), None
    if not isinstance(d, dict) or set(d) != {"key", "value"}:
        return "bad", tr("sandbox.rec_fields"), None
    if d["key"] != CONSENT_KEY:
        return "bad", tr("sandbox.rec_key", key=CONSENT_KEY), None
    if not isinstance(d["value"], str) or not VALUE_RX.fullmatch(d["value"]):
        return "bad", tr("sandbox.rec_value"), None
    return "ok", "", d["value"]


def consent_problem(ws, info, env=None):
    state, why, value = read_consent(ws)
    path = consent_path(ws)
    if state == "absent":
        return tr("sandbox.no_record", path=path)
    if state == "bad":
        return tr("sandbox.record_unusable", reason=why, path=path)
    if value != consent_value(info, env):
        return tr("sandbox.record_mismatch", path=path)
    return None


def validate_consent_answer(raw, run=None, env=None):
    v = raw.strip() if isinstance(raw, str) else ""
    if VALUE_RX.fullmatch(v):
        return v
    if v != PHRASE:
        raise ValueError(tr("sandbox.enter_phrase", phrase=PHRASE))
    try:
        info = dockerenv.info(run, env)
    except dockerenv.DockerError as e:
        raise ValueError(tr("sandbox.daemon_unknown", error=e)) from e
    if dockerenv.is_rootless(info):
        raise ValueError(tr("sandbox.rootless_no_consent"))
    return consent_value(info, env)


STAGE_RX = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*\S+\s+AS\s+devel\s*(?:#.*)?$", re.I)
SKIP_DIRS = (".git", "node_modules", ".venv", "__pycache__")
MAX_DEPTH = 3
LIBC_SCRIPT = (
    'for f in /lib/ld-musl-* /usr/lib/ld-musl-* /lib/libc.musl-*; do [ -e "$f" ] && { echo musl; exit 0; }; done; '
    'for f in /lib64/ld-linux-* /lib/ld-linux-* /lib/*-linux-gnu/libc.so.6 /usr/lib/*-linux-gnu/libc.so.6 /usr/lib64/libc.so.6 /lib64/libc.so.6; '
    'do [ -e "$f" ] && { echo glibc; exit 0; }; done; echo unknown')
SAFE_RUN = ["run", "--rm", "--pull=never", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--label", "herdr-tracks.preflight=1"]
INIT_CMD = "python3 -I " + tool_paths.init_tool("init.py").replace("{", "{{").replace("}", "}}") + " --ws {ws} --config <config file>"


def find_devel_dockerfile(src):
    base = os.path.abspath(src)
    for d, dirs, files in os.walk(base):
        depth = 0 if d == base else os.path.relpath(d, base).count(os.sep) + 1
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS) if depth < MAX_DEPTH else []
        for f in sorted(files):
            if not (f == "Dockerfile" or f.startswith("Dockerfile.") or f.endswith((".Dockerfile", ".dockerfile"))):
                continue
            try:
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    if any(STAGE_RX.match(line) for line in fh):
                        return os.path.join(d, f)
            except OSError:
                continue
    return None


def _check(name, ok, detail, fix=""):
    return {"name": name, "ok": ok, "detail": detail, "fix": "" if ok else fix}


def _result(conf, checks, warnings):
    failed = [c for c in checks if not c["ok"]]
    problems = [f"{c['name']}: {c['detail']}" for c in failed]
    hint = "" if not failed else tr("sandbox.hint", fixes="; ".join(tr("sandbox.fix_item", name=c['name'], fix=c['fix']) for c in failed))
    return {"enabled": conf["enabled"], "skipped": False, "ok": not failed, "checks": checks, "problems": problems,
            "warnings": warnings, "hint": hint}


def _image_libc(run, image, env):
    rc, out, err = dockerenv.call(run, [*SAFE_RUN, "--name", f"cc-libc-{secrets.token_hex(8)}",
                                       "--entrypoint", "sh", image, "-c", LIBC_SCRIPT], env)
    lines = (out or "").strip().splitlines()
    libc = lines[-1].strip() if lines else ""
    if rc == 125 or "Unable to find image" in (err or ""):
        return _check("image-libc", False, tr("sandbox.image_absent", image=image), tr("sandbox.image_absent_fix"))
    if rc == 0 and libc == "glibc":
        return _check("image-libc", True, tr("sandbox.glibc", image=image))
    if rc == 0 and libc == "musl":
        return _check("image-libc", False, tr("sandbox.musl", image=image), tr("sandbox.musl_fix"))
    return _check("image-libc", False, tr("sandbox.libc_unknown", image=image, rc=rc, output=libc or tr("sandbox.empty")), tr("sandbox.libc_unknown_fix"))


def _path_probe(run, image, ws, env):
    box = os.path.join(ws, ".box")
    probe_dir = None
    try:
        os.makedirs(box, exist_ok=True)
        probe_dir = tempfile.mkdtemp(prefix="sbx-probe-", dir=box)
        os.chmod(probe_dir, 0o755)
        nonce = secrets.token_hex(16)
        with open(os.path.join(probe_dir, "probe"), "w", encoding="utf-8") as f:
            f.write(nonce)
        os.chmod(os.path.join(probe_dir, "probe"), 0o644)
        rc, out, _ = dockerenv.call(run, [*SAFE_RUN, "--name", f"cc-mount-{secrets.token_hex(8)}",
                                         "-v", f"{os.path.realpath(probe_dir)}:/probe:ro", "--entrypoint", "cat", image,
                                         "/probe/probe"], env)
    except OSError as e:
        return _check("path-consistency", False, tr("sandbox.probe_create", error=type(e).__name__), tr("sandbox.probe_create_fix", path=box))
    finally:
        if probe_dir:
            shutil.rmtree(probe_dir, ignore_errors=True)
    if rc == 0 and out.strip() == nonce:
        return _check("path-consistency", True, tr("sandbox.path_ok"))
    return _check("path-consistency", False, tr("sandbox.path_bad"), tr("sandbox.path_bad_fix"))


IMAGE_PREFIX_KEY = {"missing": "sandbox.image_missing", "outdated": "sandbox.image_outdated", "bad-labels": "sandbox.image_bad_labels"}


def _agent_image(conf, ws, run, env):
    st = sandbox_image.status(ws, conf, run=run, env=env)
    fix = tr("sandbox.agent_image_fix", command=INIT_CMD.format(ws=ws))
    if st.state == "ok":
        return _check("agent-image", True, st.detail)
    if st.state == "not-applicable":
        return _check("agent-image", True, st.detail)
    return _check("agent-image", False, f"{tr(IMAGE_PREFIX_KEY.get(st.state, 'sandbox.image_unusable'))}: {st.detail}", fix)


def _preflight(conf, ws, run, env):
    checks, warnings = [], []
    import target
    src = target.path(ws)
    found = find_devel_dockerfile(src)
    checks.append(_check("devel-dockerfile", bool(found),
                         tr("sandbox.devel_found", path=found) if found else tr("sandbox.devel_missing", src=src),
                         tr("sandbox.devel_fix")))
    try:
        info = dockerenv.info(run, env)
    except dockerenv.DockerError as e:
        checks.append(_check("docker", False, str(e), tr("sandbox.docker_fix")))
        return _result(conf, checks, warnings)
    checks.append(_check("docker", True, tr("sandbox.docker_ok")))
    if dockerenv.is_rootless(info):
        checks.append(_check("rootless", True, tr("sandbox.rootless_ok")))
    else:
        warnings.append(tr("sandbox.rootful_warning"))
        why = consent_problem(ws, info, env)
        checks.append(_check("rootless", why is None, tr("sandbox.rootful_consented") if why is None else why,
                             tr("sandbox.rootful_fix", command=INIT_CMD.format(ws=ws), phrase=PHRASE)))
    if not all(c["ok"] for c in checks):
        return _result(conf, checks, warnings)
    checks.append(_image_libc(run, conf["base_image"], env))
    if checks[-1]["ok"]:
        checks.append(_path_probe(run, conf["base_image"], ws, env))
    if checks[-1]["ok"]:
        checks.append(_agent_image(conf, ws, run, env))
    return _result(conf, checks, warnings)


def preflight(cfg, ws, run=None, env=None):
    conf = load_config(cfg)
    if not conf["enabled"]:
        return {"enabled": False, "skipped": True, "ok": True, "checks": [], "problems": [], "warnings": [], "hint": ""}
    try:
        return _preflight(conf, ws, run, env)
    except Exception as e:  # noqa: BLE001
        return _result(conf, [_check("preflight", False, tr("sandbox.preflight_error", error=f"{type(e).__name__}: {e}"), tr("sandbox.preflight_error_fix"))], [])


def gate(cfg, ws, run=None, err=None):
    res = preflight(cfg, ws, run=run)
    for w in res["warnings"]:
        print(tr("sandbox.warning", warning=w), file=err or sys.stderr)
    return (None if res["ok"] else SANDBOX_BLOCKED_EXIT), res


def blocked_payload(res, issue=None):
    out = {"status": "sandbox-preflight-failed", "error": tr("sandbox.blocked", problems="; ".join(res["problems"])),
           "problems": res["problems"], "checks": [c for c in res["checks"] if not c["ok"]], "hint": res["hint"]}
    if issue is not None:
        out["blocked"] = issue
    return out
