"""Sandbox agent image (#281, parent #154): wraps one layer on top of the user-specified [sandbox] base_image (FROM it) and adds the claude, codex and agy CLIs
at the versions pinned in sandbox/versions.toml. Later switching to the base's own agent stage is a separate issue.

The image is shared by all issues: it carries the label herdr-tracks.shared=1 and never herdr-tracks.issue=<n>, and no issue cleanup ever removes it
(only an explicit user command does; nothing in this module removes an image).
Hard rules and where they are enforced:
  - the label rule: dockerenv.guard_args (every docker build must carry herdr-tracks.shared=1 and no herdr-tracks.issue label, no token-like build arguments, no secrets), and build() re-checks the built image;
  - consent: build() refuses unless called with consent=True and interactive=True (the init item passes these only from init interactive mode, see init/init_sandbox_image.py);
  - not applicable (sandbox not enabled, or no devel stage in the repo): status() says so and build() refuses.
The three binaries are downloaded and hash-verified on the host into the fixed build context <ws>/.box/sandbox-image (visible to the daemon, like the preflight probe),
then copied in by sandbox/Dockerfile.agent; the build runs with --pull=false --network none, and its only build argument is BASE_IMAGE: no token or login file reaches the build.
Docker is always called through dockerenv.call (socket guard).
"""
import collections
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import tomllib
import urllib.request

import dockerenv

HERE = os.path.dirname(os.path.abspath(__file__))
SANDBOX_DIR = os.path.abspath(os.path.join(HERE, "..", "sandbox"))
DOCKERFILE = os.path.join(SANDBOX_DIR, "Dockerfile.agent")
VERSIONS = os.path.join(SANDBOX_DIR, "versions.toml")
CLIS = ("claude", "codex", "agy")
LABEL_SHARED = "herdr-tracks.shared"
LABEL_ISSUE = "herdr-tracks.issue"
LABEL_BASE = "herdr-tracks.base"
LABEL_RECIPE = "herdr-tracks.recipe"
LABEL_CLI = "herdr-tracks.cli."
TAG_REPO = "herdr-tracks-sandbox"
CONTEXT_REL = (".box", "sandbox-image")
MAX_BINARY_BYTES = 2 * 1024 ** 3
Status = collections.namedtuple("Status", "state detail")


class ImageError(Exception):
    pass


class BuildRefused(ImageError):
    pass


# ---- versions.toml ----
ENTRY_KEYS = {"version", "url", "sha512", "member"}
VERSION_RX = re.compile(r"\d+\.\d+\.\d+")
SHA512_RX = re.compile(r"[0-9a-f]{128}")


def load_versions(path=None):
    """Parse and validate versions.toml: exactly the three CLIs, each exactly pinned (X.Y.Z, https url containing the version, hex sha512, relative member path)."""
    path = path or VERSIONS
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"Cannot read {path}: {type(e).__name__}") from e
    if sorted(data) != sorted(CLIS):
        raise ValueError(f"versions.toml must contain exactly the entries {', '.join(CLIS)} (found: {', '.join(sorted(data)) or 'none'})")
    out = {}
    for name in CLIS:
        e = data[name]
        if not isinstance(e, dict) or set(e) != ENTRY_KEYS or any(not isinstance(v, str) for v in e.values()):
            raise ValueError(f"[{name}] must have exactly the string keys {', '.join(sorted(ENTRY_KEYS))}")
        if not VERSION_RX.fullmatch(e["version"]):
            raise ValueError(f"[{name}] version must be pinned exactly as X.Y.Z (no ranges, no latest): {e['version']!r}")
        if not e["url"].startswith("https://") or e["version"] not in e["url"]:
            raise ValueError(f"[{name}] url must be https and contain the pinned version {e['version']}")
        if not SHA512_RX.fullmatch(e["sha512"]):
            raise ValueError(f"[{name}] sha512 must be 128 lowercase hex digits")
        m = e["member"]
        if not m or m.startswith("/") or ".." in m.split("/"):
            raise ValueError(f"[{name}] member must be a relative path inside the archive")
        out[name] = dict(e)
    return out


# ---- Dockerfile structure ----
FORBIDDEN_WORD = re.compile(r"\b(docker|docker\.io|docker-ce|docker-ce-cli|docker-cli|podman|openssh|openssh-client|openssh-server|ssh|sshd|scp)\b", re.I)
SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|API_?KEY|PRIVATE", re.I)


def _instructions(text):
    """Logical Dockerfile instructions (comments dropped, line continuations joined) as (keyword, rest)."""
    out, cur = [], ""
    for raw in text.splitlines():
        line = raw.strip()
        if not cur and (not line or line.startswith("#")):
            continue
        if line.startswith("#"):
            continue
        cur += (" " if cur else "") + line.rstrip("\\").strip()
        if line.endswith("\\"):
            continue
        kw, _, rest = cur.partition(" ")
        out.append((kw.upper(), rest.strip()))
        cur = ""
    if cur:
        kw, _, rest = cur.partition(" ")
        out.append((kw.upper(), rest.strip()))
    return out


def dockerfile_problems(text):
    """Structure check of the wrapper Dockerfile; returns a list of problems (empty means fine).
    Allowed: a single `ARG BASE_IMAGE`, a single `FROM ${BASE_IMAGE}`, and COPY of only the three CLI binaries; never docker, ssh, credentials, tokens, ADD, or herdr-tracks labels."""
    ins = _instructions(text)
    problems = []
    if not ins:
        return ["the Dockerfile is empty"]
    froms = [i for i, (kw, _) in enumerate(ins) if kw == "FROM"]
    if len(froms) != 1:
        problems.append(f"exactly one FROM is required (found {len(froms)})")
    elif ins[froms[0]][1] != "${BASE_IMAGE}":
        problems.append("FROM must be exactly ${BASE_IMAGE} (the user-specified base image; no stage name, no fixed image)")
    for idx, (kw, rest) in enumerate(ins):
        if kw == "ARG":
            if rest != "BASE_IMAGE" or (froms and idx > froms[0]):
                problems.append(f"the only allowed ARG is `ARG BASE_IMAGE` before FROM: ARG {rest}")
        elif kw == "ADD":
            problems.append("ADD is not allowed (the binaries are verified on the host and copied with COPY)")
        elif kw == "COPY":
            parts = rest.split()
            srcs, dst = parts[:-1], parts[-1] if parts else ""
            if any(p.startswith("--") for p in parts) or not srcs or any(s not in CLIS for s in srcs) or dst != "/usr/local/bin/":
                problems.append(f"COPY may only copy {', '.join(CLIS)} into /usr/local/bin/: COPY {rest}")
        elif kw == "ENV" and SECRET_NAME.search(rest.split("=", 1)[0].split()[0] if rest else ""):
            problems.append(f"ENV must not carry a token or credential: {rest.split('=', 1)[0]}")
        elif kw == "LABEL" and "herdr-tracks" in rest:
            problems.append("LABEL must not set herdr-tracks labels (the build script writes them)")
        if kw not in ("FROM", "ARG") and FORBIDDEN_WORD.search(rest):
            problems.append(f"the image must contain no docker or ssh: {kw} {rest}")
    return problems


# ---- tag and labels ----

def image_tag(base_image):
    return f"{TAG_REPO}:{hashlib.sha256(base_image.encode('utf-8')).hexdigest()[:12]}"


def _recipe(versions, dockerfile_text):
    blob = dockerfile_text + "\n" + json.dumps(versions, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def expected_labels(base_image, versions, dockerfile_text):
    labels = {LABEL_SHARED: "1", LABEL_BASE: base_image, LABEL_RECIPE: _recipe(versions, dockerfile_text)}
    for n in CLIS:
        labels[LABEL_CLI + n] = versions[n]["version"]
    return labels


def _read_dockerfile():
    with open(DOCKERFILE, encoding="utf-8") as f:
        return f.read()


# ---- status ----

def applicable(ws, conf):
    """(True, "") or (False, reason): the image is only for an enabled sandbox whose repo has its own devel stage."""
    if not conf.get("enabled"):
        return False, "the sandbox is not enabled"
    import sandbox          # imported here: sandbox.py calls this module in its preflight
    found = sandbox.find_devel_dockerfile(os.path.join(ws, "src"))
    if not found:
        return False, f"no Dockerfile with a devel stage under {os.path.join(ws, 'src')} (the repo has no docker environment of its own)"
    return True, ""


def _inspect(run, tag, env):
    rc, out, err = dockerenv.call(run, ["image", "inspect", "--format", "{{json .Config.Labels}}", tag], env)
    if rc != 0:
        if "No such" in (err or "") or "no such" in (err or ""):
            return None
        raise dockerenv.DockerError(f"docker image inspect failed (exit code {rc}): {' '.join((err or out or '').split())[:200]}")
    try:
        labels = json.loads(out)
    except ValueError as e:
        raise dockerenv.DockerError("Cannot parse the labels of the image") from e
    if labels is None:
        return {}
    if not isinstance(labels, dict):
        raise dockerenv.DockerError("The image labels are not an object")
    return labels


def status(ws, conf, run=None, env=None, versions=None):
    """State of the shared image for this base_image: not-applicable, ok, missing, outdated, or bad-labels (an issue label, or no shared label). Read-only; never builds."""
    ok, why = applicable(ws, conf)
    if not ok:
        return Status("not-applicable", f"not applicable: {why}")
    versions = versions or load_versions()
    text = _read_dockerfile()
    problems = dockerfile_problems(text)
    if problems:
        raise ImageError("The wrapper Dockerfile is not acceptable: " + "; ".join(problems))
    tag = image_tag(conf["base_image"])
    labels = _inspect(run, tag, env)
    if labels is None:
        return Status("missing", f"The sandbox image {tag} does not exist locally")
    issue = sorted(k for k in labels if k.startswith(LABEL_ISSUE))
    if issue or labels.get(LABEL_SHARED) != "1":
        return Status("bad-labels", f"The sandbox image {tag} has wrong labels: it must carry {LABEL_SHARED}=1 and no {LABEL_ISSUE} label"
                                    + (f" (found: {', '.join(issue)})" if issue else ""))
    want = expected_labels(conf["base_image"], versions, text)
    diff = sorted(k for k, v in want.items() if labels.get(k) != v)
    if diff:
        return Status("outdated", f"The sandbox image {tag} is outdated (labels differ: {', '.join(diff)}); the pinned versions, the base image or the Dockerfile changed")
    return Status("ok", f"The sandbox image {tag} exists and matches the pinned versions")


# ---- build ----

def default_fetch(url, dest):
    """Download an https url to dest (streamed; sends no credentials). Replaceable in tests."""
    if not url.startswith("https://"):
        raise ImageError("Refusing to download from a non-https url")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:    # noqa: S310  https only, checked above
            shutil.copyfileobj(r, f, 1 << 20)
    except OSError as e:
        raise ImageError(f"Download failed: {type(e).__name__}") from e


def _sha512(path):
    h = hashlib.sha512()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract(archive, member, dest):
    try:
        with tarfile.open(archive, "r:*") as tf:
            m = tf.getmember(member)
            if not m.isreg() or m.size > MAX_BINARY_BYTES:
                raise ImageError(f"Archive member {member} is not a regular file of acceptable size")
            with tf.extractfile(m) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
    except (KeyError, tarfile.TarError, OSError) as e:
        raise ImageError(f"Cannot extract {member}: {type(e).__name__}") from e
    os.chmod(dest, 0o755)


def _check_extra_labels(extra):
    for k, v in (extra or {}).items():
        if not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", k) or "=" in v:
            raise BuildRefused(f"Refusing extra label {k!r}: invalid key or value")
        if k.startswith("herdr-tracks"):
            raise BuildRefused(f"Refusing extra label {k}: herdr-tracks labels are written only by the build script "
                               f"({LABEL_SHARED}=1 always, never {LABEL_ISSUE})")


def _context_dir(ws):
    box = os.path.join(ws, CONTEXT_REL[0])
    ctx = os.path.join(box, CONTEXT_REL[1])
    root = os.path.realpath(ws)
    os.makedirs(box, exist_ok=True)
    if os.path.islink(box) or os.path.islink(ctx) or not os.path.realpath(box).startswith(root + os.sep):
        raise ImageError(f"Refusing to build: {box} or {ctx} is a symlink or outside the workspace")
    shutil.rmtree(ctx, ignore_errors=True)
    os.makedirs(ctx)
    return ctx


def build(ws, conf, run=None, env=None, fetch=None, versions=None, interactive=False, consent=False, extra_labels=None):
    """Build the shared image. Refuses (BuildRefused, nothing downloaded or built) unless consent is True and interactive is True,
    and when not applicable or when an existing image carries wrong labels. An image that is already ok is not rebuilt (idempotent). Never removes an image."""
    if consent is not True or interactive is not True:
        raise BuildRefused("Refusing to build the sandbox image: it is built only after the user consents in init interactive mode (a flag, an agent or a non-interactive run does not count)")
    _check_extra_labels(extra_labels)
    versions = versions or load_versions()
    st = status(ws, conf, run=run, env=env, versions=versions)
    if st.state == "not-applicable":
        raise BuildRefused("Refusing to build: " + st.detail)
    if st.state == "ok":
        return st
    if st.state == "bad-labels":
        raise BuildRefused(st.detail + ". It is not overwritten and not deleted (images are removed only by an explicit user command); handle it yourself")
    text = _read_dockerfile()
    tag = image_tag(conf["base_image"])
    ctx = _context_dir(ws)
    dl = tempfile.mkdtemp(prefix="dl-", dir=os.path.dirname(ctx))
    try:
        for n in CLIS:
            archive = os.path.join(dl, n + ".archive")
            (fetch or default_fetch)(versions[n]["url"], archive)
            if _sha512(archive) != versions[n]["sha512"]:
                raise ImageError(f"The downloaded {n} archive does not match the pinned sha512; refusing to build")
            _extract(archive, versions[n]["member"], os.path.join(ctx, n))
        shutil.copyfile(DOCKERFILE, os.path.join(ctx, "Dockerfile"))
        labels = dict(expected_labels(conf["base_image"], versions, text), **(extra_labels or {}))
        argv = ["build", "--pull=false", "--network", "none", "--build-arg", f"BASE_IMAGE={conf['base_image']}", "-t", tag, "-f", os.path.join(ctx, "Dockerfile")]
        for k, v in labels.items():
            argv += ["--label", f"{k}={v}"]
        rc, _, err = dockerenv.call(run, [*argv, ctx], env)
        if rc != 0:
            raise ImageError(f"docker build failed (exit code {rc}): {' '.join((err or '').split())[-200:]}")
    finally:
        shutil.rmtree(dl, ignore_errors=True)
        shutil.rmtree(ctx, ignore_errors=True)
    after = status(ws, conf, run=run, env=env, versions=versions)
    if after.state != "ok":
        raise ImageError(f"The built image failed verification, so the build is reported as failed (the image is not deleted): {after.detail}")
    return after
