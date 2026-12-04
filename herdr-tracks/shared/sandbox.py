"""Settings and preflight of the docker sandbox (#280, parent #154): the [sandbox] section of the config file, the preflight, and the rootless consent record.

Settings (everything is off by default; if nothing is written there is no sandbox and existing flows are unaffected):
  [sandbox]
  enabled        = false     # default false; the preflight runs only when true
  base_image     = ""        # local image built from the repo's own devel stage (for example proj:devel); required when enabled = true
  extra_packages = []        # package names to install when wrapping another layer (excluding docker and ssh)
Unknown keys and type errors are always refused (ValueError). This is also where two hard rules are enforced: there is no key for mounts, sockets or environment variables,
so an agent container cannot get the docker socket through settings; there is no key such as memory/cpus/pids and no default resource limit (host resources are shared).
This module starts no process: docker is always called through dockerenv.call (which has the socket guard).
"""
import json
import os
import re
import secrets
import shutil
import sys
import tempfile

import dockerenv
import sandbox_image
from init_i18n import tr

ALLOWED_KEYS = ("enabled", "base_image", "extra_packages")
MAX_PACKAGES = 64
DENIED_PACKAGES = ("docker", "docker.io", "docker-ce", "docker-ce-cli", "docker-cli", "podman", "openssh", "openssh-client", "ssh")
IMAGE_RX = re.compile(r"^[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)*(?::[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?"
                      r"(?:@sha256:[0-9a-f]{64})?$")
SANDBOX_BLOCKED_EXIT = 7            # exit code when the preflight fails (differs from 6 of the use preflight and 5 of the coordinator)
CHECK_NAMES = ("devel-dockerfile", "docker", "rootless", "image-libc", "path-consistency", "agent-image")
PACKAGE_RX = re.compile(r"^[a-z0-9][a-z0-9+._-]*(?:=[A-Za-z0-9.+:~_-]+)?$")


def load_config(cfg):
    """Config file (already-parsed dict) -> {"enabled", "base_image", "extra_packages"}; with no [sandbox] everything takes the defaults (off)."""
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


# ---- rootless consent record ----
# The record is the answer file of the guided setup (written through a TTY by init interactive mode, see init/init_sandbox.py), with fixed content {"key", "value"},
# and the value is "non-rootless:<daemon fingerprint>". The preflight reads and verifies this file itself and does not trust init.json's done.
CONSENT_KEY = "sandbox_rootless_consent"
PHRASE = "agree-non-rootless"                   # the consent phrase the user must type by hand in a TTY; Enter, y and yes do not count
PREFIX = "non-rootless:"
VALUE_RX = re.compile(r"non-rootless:[0-9a-f]{16}")
MAX_RECORD_BYTES = 4096


def consent_path(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", CONSENT_KEY + ".json")


def consent_value(info, env=None):
    """The consent value for that daemon: the prefix plus the daemon fingerprint (ID, name, data directory, DOCKER_HOST)."""
    return PREFIX + dockerenv.fingerprint(info, env)


def read_consent(ws):
    """Read-only: returns (state, description, value); state is absent/bad/ok. Strict format: a regular file (not a symlink, and no symlink anywhere on the path),
    size-limited, exactly the two fields key and value, and both key and value in the right format; any mismatch is bad, with no repair and no guessing."""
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
    """Whether the current docker has a valid consent record: None if valid, otherwise the reason (including the record path)."""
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
    """Validation and normalization for init's guided question: entering the consent phrase -> returns the value bound to the current daemon; a value already in the stored format passes unchanged (for read-back checks, does not call docker).
    Any other input (empty string, y, yes, different case, extra text) is not consent. Rootless, or docker being unreachable, cannot be consented to."""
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


# ---- preflight ----
STAGE_RX = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*\S+\s+AS\s+devel\s*(?:#.*)?$", re.I)
SKIP_DIRS = (".git", "node_modules", ".venv", "__pycache__")
MAX_DEPTH = 3
LIBC_SCRIPT = (
    'for f in /lib/ld-musl-* /usr/lib/ld-musl-* /lib/libc.musl-*; do [ -e "$f" ] && { echo musl; exit 0; }; done; '
    'for f in /lib64/ld-linux-* /lib/ld-linux-* /lib/*-linux-gnu/libc.so.6 /usr/lib/*-linux-gnu/libc.so.6 /usr/lib64/libc.so.6 /lib64/libc.so.6; '
    'do [ -e "$f" ] && { echo glibc; exit 0; }; done; echo unknown')
SAFE_RUN = ["run", "--rm", "--pull=never", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--label", "herdr-tracks.preflight=1"]
INIT_CMD = "python3 -I herdr-tracks/init/init.py --ws {ws} --config <config file>"


def find_devel_dockerfile(src):
    """Find a Dockerfile containing `FROM … AS devel` in src (a checkout of the repo's default branch); at most 3 levels deep, skipping directories such as .git. Returns None if not found."""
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
    rc, out, err = dockerenv.call(run, [*SAFE_RUN, "--entrypoint", "sh", image, "-c", LIBC_SCRIPT], env)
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
    """Write a random probe file in <ws>/.box and read it back from a disposable container with a read-only mount: when the path the daemon sees differs from the working environment (a remote daemon or a different namespace),
    a root daemon commonly silently creates an empty directory, so failing to read the probe back is judged a failure."""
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
        rc, out, _ = dockerenv.call(run, [*SAFE_RUN, "-v", f"{os.path.realpath(probe_dir)}:/probe:ro", "--entrypoint", "cat", image,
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
    """The shared agent image (#281, built by the init item sandbox-image) must exist locally, carry herdr-tracks.shared=1 and match the pinned versions; the preflight never builds it."""
    st = sandbox_image.status(ws, conf, run=run, env=env)
    fix = tr("sandbox.agent_image_fix", command=INIT_CMD.format(ws=ws))
    if st.state == "ok":
        return _check("agent-image", True, st.detail)
    if st.state == "not-applicable":
        return _check("agent-image", True, st.detail)
    return _check("agent-image", False, f"{tr(IMAGE_PREFIX_KEY.get(st.state, 'sandbox.image_unusable'))}: {st.detail}", fix)


def _preflight(conf, ws, run, env):
    checks, warnings = [], []
    found = find_devel_dockerfile(os.path.join(ws, "src"))
    checks.append(_check("devel-dockerfile", bool(found),
                         tr("sandbox.devel_found", path=found) if found else tr("sandbox.devel_missing", src=os.path.join(ws, 'src')),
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
        return _result(conf, checks, warnings)       # if any earlier check failed, run no container on the daemon
    checks.append(_image_libc(run, conf["base_image"], env))
    if checks[-1]["ok"]:
        checks.append(_path_probe(run, conf["base_image"], ws, env))
    if checks[-1]["ok"]:
        checks.append(_agent_image(conf, ws, run, env))
    return _result(conf, checks, warnings)


def preflight(cfg, ws, run=None, env=None):
    """Sandbox preflight. A bad config file raises ValueError; when not enabled it returns {skipped: True, ok: True}, calls no docker and writes nothing.
    Once enabled, any failure (including an error in the preflight itself) is ok = False, and no argument or environment variable can skip or downgrade it.
    run and env are for test injection only (fake docker, fixed environment)."""
    conf = load_config(cfg)
    if not conf["enabled"]:
        return {"enabled": False, "skipped": True, "ok": True, "checks": [], "problems": [], "warnings": [], "hint": ""}
    try:
        return _preflight(conf, ws, run, env)
    except Exception as e:  # noqa: BLE001  fail-closed: an error in the preflight itself must not let it through
        return _result(conf, [_check("preflight", False, tr("sandbox.preflight_error", error=f"{type(e).__name__}: {e}"), tr("sandbox.preflight_error_fix"))], [])


def gate(cfg, ws, run=None, err=None):
    """The single call point for launch entries (lead_run, coordinator dispatch): returns (None, result) to let through, or (SANDBOX_BLOCKED_EXIT, result) to block;
    warnings (for example not rootless) are printed to err (stderr by default). A config error raises ValueError, which the caller reports as a configuration error."""
    res = preflight(cfg, ws, run=run)
    for w in res["warnings"]:
        print(tr("sandbox.warning", warning=w), file=err or sys.stderr)
    return (None if res["ok"] else SANDBOX_BLOCKED_EXIT), res


def blocked_payload(res, issue=None):
    """JSON printed to stdout when blocked (shared by all entries, fixed format)."""
    out = {"status": "sandbox-preflight-failed", "error": tr("sandbox.blocked", problems="; ".join(res["problems"])),
           "problems": res["problems"], "checks": [c for c in res["checks"] if not c["ok"]], "hint": res["hint"]}
    if issue is not None:
        out["blocked"] = issue
    return out
