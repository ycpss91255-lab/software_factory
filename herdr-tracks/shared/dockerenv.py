"""Shared docker environment (#280): rootless detection, daemon fingerprint, read-only `docker info`, and the single entry for every docker call.

#248 (docker cleanup and rootless check) reuses is_rootless/info from here instead of writing its own; the sandbox preflight (sandbox.py) also calls docker only through call().
The enforcement point of the hard rule "the agent container never gets the docker socket" is guard_args: call() and default_run() both check the arguments of every run/create first,
mounting a socket (including via symlinks or a parent directory), DOCKER_HOST, --privileged, --device, --volumes-from, or switching the daemon (-H/--context) always raises DockerError,
and no runner (including a fake docker in tests) can get around it. Runner interface: run(argv) -> (exit code, stdout, stderr); argv does not include the leading docker.
"""
import csv
import hashlib
import json
import os
import re
import stat
import subprocess

from init_i18n import tr


class DockerError(Exception):
    pass


TIMEOUT = 120
BUILD_TIMEOUT = 3600                 # a build downloads and copies about 1 GB, so it gets far more time than a query
SOCKET_PATHS = ("/var/run/docker.sock", "/run/docker.sock", "/var/run/podman/podman.sock", "/run/podman/podman.sock",
                "/run/containerd/containerd.sock", "/var/run/containerd/containerd.sock")
FORBIDDEN_ENV = ("DOCKER_HOST", "CONTAINER_HOST")
CREATE_COMMANDS = ("run", "create")
GLOBAL_HOST_FLAGS = ("-H", "--host", "--context")


def _short(text, n=200):
    return " ".join((text or "").split())[:n]


def default_run(argv):
    """Actually run docker (the only place that starts a docker process): arguments are a list, no shell; guard_args first. Returns (exit code, stdout, stderr)."""
    guard_args(argv)
    is_build = list(argv)[:1] == ["build"] or list(argv)[:2] == ["image", "build"]
    try:
        p = subprocess.run(["docker", *argv], capture_output=True, text=True, timeout=BUILD_TIMEOUT if is_build else TIMEOUT)
    except FileNotFoundError as e:
        raise DockerError(tr("docker.not_found")) from e
    except (OSError, subprocess.SubprocessError) as e:
        raise DockerError(tr("docker.run_failed", error=type(e).__name__)) from e
    return p.returncode, p.stdout, p.stderr


def call(run, argv, env=None):
    """The single entry for every docker call: guard_args first, then hand over to the runner (default default_run). A runner that raises OSError means docker is unusable."""
    guard_args(argv, env)
    try:
        return (run or default_run)(list(argv))
    except DockerError:
        raise
    except OSError as e:
        raise DockerError(tr("docker.cannot_run", error=type(e).__name__)) from e


def info(run=None, env=None):
    """Read-only `docker info`, returns the parsed dict; if it cannot connect or the output is not a JSON object, always raises DockerError."""
    rc, out, err = call(run, ["info", "--format", "{{json .}}"], env)
    if rc != 0:
        raise DockerError(tr("docker.cannot_connect", rc=rc, output=_short(err or out)))
    try:
        d = json.loads(out)
    except ValueError as e:
        raise DockerError(tr("docker.info_unparsable")) from e
    if not isinstance(d, dict):
        raise DockerError(tr("docker.info_not_object"))
    return d


def is_rootless(info_dict):
    """Whether the daemon is rootless: SecurityOptions in docker info has name=rootless. A missing field or wrong type is always treated as "not rootless" (better to require consent)."""
    opts = info_dict.get("SecurityOptions") if isinstance(info_dict, dict) else None
    if not isinstance(opts, list):
        return False
    return any(isinstance(o, str) and "name=rootless" in o.split(",") for o in opts)


def fingerprint(info_dict, env=None):
    """Daemon fingerprint (for binding the consent record): ID, name, data directory plus DOCKER_HOST; if the daemon is replaced or rebuilt, or points to another endpoint, the fingerprint differs."""
    environ = os.environ if env is None else env
    parts = [str(info_dict.get(k) or "") for k in ("ID", "Name", "DockerRootDir")] if isinstance(info_dict, dict) else []
    if not any(parts):
        raise DockerError(tr("docker.no_identity"))
    parts.append(environ.get("DOCKER_HOST", ""))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


# ---- docker socket guard ----

def _real(path):
    return os.path.realpath(path)


def known_sockets(env=None):
    """Known docker/container daemon sockets (both the literal path and the resolved path count)."""
    environ = os.environ if env is None else env
    found = list(SOCKET_PATHS)
    xdg = environ.get("XDG_RUNTIME_DIR")
    if xdg:
        found += [os.path.join(xdg, "docker.sock"), os.path.join(xdg, "podman", "podman.sock")]
    home = environ.get("HOME") or os.path.expanduser("~")
    found += [os.path.join(home, ".docker", "run", "docker.sock"), f"/run/user/{os.getuid()}/docker.sock"]
    host = environ.get("DOCKER_HOST", "")
    if host.startswith("unix://"):
        found.append(host[len("unix://"):])
    return found


def _is_socket(path):
    try:
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


def _is_ancestor(parent, child):
    parent, child = parent.rstrip(os.sep) or os.sep, child.rstrip(os.sep) or os.sep
    return child == parent or parent == os.sep or child.startswith(parent + os.sep)


def _bind_problem(src, socks):
    """Whether a mount source touches a socket: it is a socket, its name looks like a socket, it is a known socket itself or a parent directory of one, or its first level directly contains a socket. Returns the reason or None."""
    if not src.startswith("/"):
        return None
    real = _real(src)
    if _is_socket(real) or real.endswith((".sock", ".socket")) or src.endswith((".sock", ".socket")):
        return tr("docker.is_socket", src=src)
    for s in socks:
        for cand in (s, _real(s)):
            if _is_ancestor(real, cand) or _is_ancestor(src.rstrip("/") or "/", cand):
                return tr("docker.socket_parent", src=src, sock=s)
    if os.path.isdir(real):
        try:
            with os.scandir(real) as it:
                for e in it:
                    if _is_socket(e.path):
                        return tr("docker.contains_socket", src=src, name=e.name)
        except OSError:
            return tr("docker.cannot_check", src=src)
    return None


VALUE_FLAGS = ("--volume", "--mount", "--env", "--env-file", "--volumes-from", "--device", "--pid", "--host", "--context",
               "--volume-driver")
BOOL_SHORT = "dituPq"            # boolean short flags of docker run; other short flags are recognized only if they take a value, listed below
VALUE_SHORT = "acehlmpuvwH"
VOLUME_NAME_RX = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def _split_flag(argv):
    """Expand arguments into (flag, value) following docker's (pflag) rules: --flag value, --flag=value, -fvalue, -f=value, chained short flags (-itv x, -itvx);
    only known long flags that take a value consume the next argument; an unrecognized short flag is always refused (fail-closed); everything after `--` is positional (image and container command). The flag of a non-flag is None."""
    i, out = 0, []
    while i < len(argv):
        a = argv[i]
        if a == "--":
            out += [(None, x) for x in argv[i + 1:]]
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            if eq:
                out.append((name, val))
            elif name in VALUE_FLAGS:
                out.append((name, argv[i + 1] if i + 1 < len(argv) else None))
                i += 1
            else:
                out.append((name, None))
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                c = a[j]
                if c in BOOL_SHORT:
                    out.append(("-" + c, None))
                    j += 1
                    continue
                if c not in VALUE_SHORT:
                    raise DockerError(tr("docker.short_flag", flag=c, arg=a))
                rest = a[j + 1:]
                if rest.startswith("="):
                    rest = rest[1:]
                elif rest == "":
                    rest = argv[i + 1] if i + 1 < len(argv) else None
                    i += 1
                out.append(("-" + c, rest))
                break
        else:
            out.append((None, a))
        i += 1
    return out


def _env_problem(value):
    name = (value or "").split("=", 1)[0].strip().upper()
    return tr("docker.env_forbidden", name=name) if name in FORBIDDEN_ENV else None


def _envfile_problem(path):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                p = _env_problem(line.lstrip()) if not line.lstrip().startswith("#") else None
                if p:
                    return tr("docker.envfile_problem", path=path, problem=p)
    except (OSError, ValueError):
        return tr("docker.envfile_unreadable", path=path)
    return None


def _csv_fields(value):
    """Parse the value of --mount by docker's rules: CSV (quotes allowed), keys case-insensitive; returns [(key, value)], and refuses if it cannot be parsed."""
    try:
        row = next(csv.reader([value or ""], strict=True), [])
    except csv.Error as e:
        raise DockerError(tr("docker.mount_unparsable", error=e)) from e
    return [(k.strip().lower(), v.strip()) for k, _, v in (part.partition("=") for part in row)]


def _source_problem(src, socks):
    """Check of one mount source: an absolute path goes through _bind_problem; a volume name (no / and not starting with . or ~) is allowed; anything else (relative path, odd name) is always refused."""
    if src.startswith("/"):
        return _bind_problem(src, socks)
    if VOLUME_NAME_RX.fullmatch(src):
        return None
    return tr("docker.bad_source", src=src)


def _check_mount(flag, value, socks):
    if flag in ("-v", "--volume"):
        src = (value or "").split(":", 1)[0]
        why = _source_problem(src, socks)
        if why:
            raise DockerError(tr("docker.mount_refused", reason=why))
        return
    fields = _csv_fields(value)
    keys = [k for k, _ in fields]
    if any(k in ("volume-opt", "volume-driver") for k in keys):
        raise DockerError(tr("docker.volume_opt"))
    types = [v for k, v in fields if k == "type"]
    sources = [v for k, v in fields if k in ("source", "src")]
    if "bind" in types and not sources:
        raise DockerError(tr("docker.bind_no_source"))
    for src in sources:
        why = _source_problem(src, socks)
        if why is None and "bind" in types and not src.startswith("/"):
            why = tr("docker.bind_relative", src=src)
        if why:
            raise DockerError(tr("docker.mount_refused", reason=why))


BUILD_COMMANDS = ("build",)
SHARED_LABEL = "herdr-tracks.shared=1"
ISSUE_LABEL_PREFIX = "herdr-tracks.issue"
BUILD_VALUE_FLAGS = ("--label", "-l", "--build-arg", "--secret", "--ssh", "--host", "--context", "-t", "--tag", "-f", "--file", "--network",
                     "--target", "--platform", "--output", "-o", "--cache-from", "--cache-to", "--add-host", "--iidfile", "--progress")
SECRETISH = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|API_?KEY|PRIVATE", re.I)


def _build_flags(args):
    """Expand the arguments of a docker build into (flag, value) pairs (--flag value, --flag=value, -fvalue); positional arguments have flag None."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            if eq:
                out.append((name, val))
            elif name in BUILD_VALUE_FLAGS:
                out.append((name, args[i + 1] if i + 1 < len(args) else None))
                i += 1
            else:
                out.append((name, None))
        elif a.startswith("-") and len(a) > 1:
            flag, rest = a[:2], a[2:]
            if flag in BUILD_VALUE_FLAGS:
                if rest.startswith("="):
                    rest = rest[1:]
                elif rest == "":
                    rest = args[i + 1] if i + 1 < len(args) else None
                    i += 1
                out.append((flag, rest))
            else:
                out.append((flag, None))
        else:
            out.append((None, a))
        i += 1
    return out


def guard_build(args):
    """Hard rule for the shared sandbox image (#281, #248): every docker build must carry the label herdr-tracks.shared=1 and never a herdr-tracks.issue label;
    no secrets, ssh forwarding or token-like build arguments; the image carries no docker, ssh or credentials."""
    labels = []
    for flag, value in _build_flags(args):
        if flag in ("--label", "-l"):
            labels.append((value or "").strip())
        elif flag in ("--secret", "--ssh"):
            raise DockerError(tr("docker.build_secret", flag=flag))
        elif flag in ("--host", "--context"):
            raise DockerError(tr("docker.switch_daemon", flag=flag))
        elif flag == "--build-arg":
            name = (value or "").split("=", 1)[0]
            if SECRETISH.search(name):
                raise DockerError(tr("docker.build_arg", name=name))
    for lab in labels:
        if lab.split("=", 1)[0].startswith(ISSUE_LABEL_PREFIX):
            raise DockerError(tr("docker.issue_label", label=lab.split("=", 1)[0]))
    if SHARED_LABEL not in labels:
        raise DockerError(tr("docker.no_shared_label", label=SHARED_LABEL))


def guard_args(argv, env=None):
    """Check the arguments of one docker call; any sign of violating "the agent container does not get the docker socket" raises DockerError.
    The first argument must be the subcommand (any global flag, for example -H, --context, -c, is always refused); only run/create, which create containers, are checked."""
    argv = list(argv)
    if any(not isinstance(a, str) for a in argv):
        raise DockerError(tr("docker.args_not_str"))
    if argv and argv[0].startswith("-"):
        raise DockerError(tr("docker.global_flag", flag=argv[0]))
    cmd = argv[0] if argv else ""
    if cmd == "container":
        cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "image" and len(argv) > 1 and argv[1] in BUILD_COMMANDS:
        guard_build(argv[2:])
        return
    if cmd in BUILD_COMMANDS:
        guard_build(argv[1:])
        return
    if cmd not in CREATE_COMMANDS:
        return
    socks = known_sockets(env)
    for flag, value in _split_flag(argv[1:]):
        if flag in GLOBAL_HOST_FLAGS:
            raise DockerError(tr("docker.switch_daemon", flag=flag))
        if flag in ("--privileged", "--device", "--volumes-from", "--volume-driver"):
            raise DockerError(tr("docker.privileged", flag=flag))
        if flag == "--pid" and (value or "").startswith("host"):
            raise DockerError(tr("docker.pid_host"))
        if flag in ("-e", "--env"):
            p = _env_problem(value)
            if p:
                raise DockerError(tr("docker.env_refused", problem=p))
        if flag == "--env-file":
            p = _envfile_problem(value or "")
            if p:
                raise DockerError(tr("docker.refusing", what=p))
        if flag in ("-v", "--volume", "--mount"):
            _check_mount(flag, value, socks)
