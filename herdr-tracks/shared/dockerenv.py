"""docker 環境共用（#280）：rootless 判定、daemon 指紋、唯讀 `docker info`、所有 docker 呼叫的唯一入口。

#248（docker 清理與 rootless 檢查）重用這裡的 is_rootless／info，不另寫一份；沙箱預檢（sandbox.py）也只經 call() 呼叫 docker。
硬規則「agent 容器永遠不取得 docker socket」的強制點在 guard_args：call() 與 default_run() 都先檢查每個 run／create 的參數，
掛 socket（含符號連結、上層目錄）、DOCKER_HOST、--privileged、--device、--volumes-from、換掉 daemon（-H／--context）一律丟 DockerError，
任何 runner（包含測試的假 docker）都繞不過。runner 介面：run(argv) -> (結束碼, stdout, stderr)；argv 不含開頭的 docker。
"""
import hashlib
import json
import os
import stat
import subprocess


class DockerError(Exception):
    pass


TIMEOUT = 120
SOCKET_PATHS = ("/var/run/docker.sock", "/run/docker.sock", "/var/run/podman/podman.sock", "/run/podman/podman.sock",
                "/run/containerd/containerd.sock", "/var/run/containerd/containerd.sock")
FORBIDDEN_ENV = ("DOCKER_HOST", "CONTAINER_HOST")
CREATE_COMMANDS = ("run", "create")
GLOBAL_HOST_FLAGS = ("-H", "--host", "--context")


def _short(text, n=200):
    return " ".join((text or "").split())[:n]


def default_run(argv):
    """真正執行 docker（唯一啟動 docker 行程的地方）：參數是清單、不經 shell；先 guard_args。回傳 (結束碼, stdout, stderr)。"""
    guard_args(argv)
    try:
        p = subprocess.run(["docker", *argv], capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError as e:
        raise DockerError("找不到 docker 指令（尚未安裝或不在 PATH）") from e
    except (OSError, subprocess.SubprocessError) as e:
        raise DockerError(f"執行 docker 失敗：{type(e).__name__}") from e
    return p.returncode, p.stdout, p.stderr


def call(run, argv, env=None):
    """所有 docker 呼叫的唯一入口：先 guard_args，再交給 runner（預設 default_run）。runner 丟 OSError 視為 docker 無法使用。"""
    guard_args(argv, env)
    try:
        return (run or default_run)(list(argv))
    except DockerError:
        raise
    except OSError as e:
        raise DockerError(f"無法執行 docker：{type(e).__name__}") from e


def info(run=None, env=None):
    """唯讀 `docker info`，回傳解析後的 dict；連不上、輸出不是 JSON 物件一律丟 DockerError。"""
    rc, out, err = call(run, ["info", "--format", "{{json .}}"], env)
    if rc != 0:
        raise DockerError(f"docker 無法連線（結束碼 {rc}）：{_short(err or out)}")
    try:
        d = json.loads(out)
    except ValueError as e:
        raise DockerError("docker info 的輸出無法解析") from e
    if not isinstance(d, dict):
        raise DockerError("docker info 的輸出不是物件")
    return d


def is_rootless(info_dict):
    """daemon 是否為 rootless：docker info 的 SecurityOptions 有 name=rootless。欄位缺少或型別不對一律視為「不是」（寧可要求同意）。"""
    opts = info_dict.get("SecurityOptions") if isinstance(info_dict, dict) else None
    if not isinstance(opts, list):
        return False
    return any(isinstance(o, str) and "name=rootless" in o.split(",") for o in opts)


def fingerprint(info_dict, env=None):
    """daemon 指紋（同意記錄綁定用）：ID、名稱、資料目錄加上 DOCKER_HOST；daemon 換了或重建、指到別的端點，指紋就不同。"""
    environ = os.environ if env is None else env
    parts = [str(info_dict.get(k) or "") for k in ("ID", "Name", "DockerRootDir")] if isinstance(info_dict, dict) else []
    if not any(parts):
        raise DockerError("docker info 沒有 ID、Name、DockerRootDir，無法辨識是哪個 daemon")
    parts.append(environ.get("DOCKER_HOST", ""))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


# ---- docker socket 守門 ----

def _real(path):
    return os.path.realpath(path)


def known_sockets(env=None):
    """已知的 docker／容器 daemon socket（字面路徑與解析後路徑都算）。"""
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
    """掛載來源是否碰到 socket：是 socket、檔名像 socket、是已知 socket 的本身或上層目錄、目錄第一層直接含 socket。回傳原因或 None。"""
    if not src.startswith("/"):
        return None
    real = _real(src)
    if _is_socket(real) or real.endswith((".sock", ".socket")) or src.endswith((".sock", ".socket")):
        return f"{src} 是 socket"
    for s in socks:
        for cand in (s, _real(s)):
            if _is_ancestor(real, cand) or _is_ancestor(src.rstrip("/") or "/", cand):
                return f"{src} 是 docker socket（{s}）本身或它的上層目錄"
    if os.path.isdir(real):
        try:
            with os.scandir(real) as it:
                for e in it:
                    if _is_socket(e.path):
                        return f"{src} 的第一層含有 socket（{e.name}）"
        except OSError:
            return f"{src} 無法檢查是否含有 socket"
    return None


VALUE_FLAGS = ("--volume", "--mount", "--env", "--env-file", "--volumes-from", "--device", "--pid", "--host", "--context",
               "-v", "-e", "-H")


def _split_flag(argv):
    """把參數展開成 (旗標, 值)：支援「--flag value」「--flag=value」「-fvalue」；只有已知會帶值的旗標才吃下一個參數
    （--rm、--privileged 這類布林旗標不吃）；非旗標的位置參數旗標為 None。"""
    i, out = 0, []
    while i < len(argv):
        a = argv[i]
        if a.startswith("--") and "=" in a:
            f, v = a.split("=", 1)
            out.append((f, v))
        elif a in VALUE_FLAGS:
            out.append((a, argv[i + 1] if i + 1 < len(argv) else None))
            i += 1
        elif a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[1] in "veH":
            out.append((a[:2], a[2:]))
        elif a.startswith("-"):
            out.append((a, None))
        else:
            out.append((None, a))
        i += 1
    return out


def _env_problem(value):
    name = (value or "").split("=", 1)[0].strip().upper()
    return f"不得傳入 {name}" if name in FORBIDDEN_ENV else None


def _envfile_problem(path):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                p = _env_problem(line.lstrip()) if not line.lstrip().startswith("#") else None
                if p:
                    return f"--env-file {path}：{p}"
    except (OSError, ValueError):
        return f"--env-file {path} 無法讀取，不能確認沒有 DOCKER_HOST"
    return None


def _mount_sources(flag, value):
    """-v／--volume／--mount 的值 → [(來源, 是否為 bind)]。"""
    if flag in ("-v", "--volume"):
        return [((value or "").split(":", 1)[0], None)]
    fields = {}
    for part in (value or "").split(","):
        k, _, v = part.partition("=")
        fields[k.strip()] = v.strip()
    src = fields.get("source") or fields.get("src") or ""
    return [(src, fields.get("type", "volume") == "bind")] if src else []


def guard_args(argv, env=None):
    """檢查一次 docker 呼叫的參數；違反「agent 容器不取得 docker socket」的任何跡象就丟 DockerError。只檢查會建立容器的 run／create。"""
    argv = [a for a in argv]
    if any(not isinstance(a, str) for a in argv):
        raise DockerError("docker 參數必須都是字串")
    flags = [f for f, _ in _split_flag(argv) if f]
    for f in flags:
        if f in GLOBAL_HOST_FLAGS:
            raise DockerError(f"拒絕 {f}：不得改用其他 daemon 或 context；docker 一律用目前環境的設定")
    rest = [a for a in argv if not a.startswith("-")]
    cmd = rest[0] if rest else ""
    if cmd == "container":
        cmd = rest[1] if len(rest) > 1 else ""
    if cmd not in CREATE_COMMANDS:
        return
    socks = known_sockets(env)
    for flag, value in _split_flag(argv):
        if flag in ("--privileged", "--device", "--volumes-from"):
            raise DockerError(f"拒絕 {flag}：agent 容器不得特權、不得掛裝置、不得繼承其他容器的掛載（docker socket 防線）")
        if flag == "--pid" and (value or "").startswith("host"):
            raise DockerError("拒絕 --pid host：agent 容器不得看到 host 行程")
        if flag in ("-e", "--env"):
            p = _env_problem(value)
            if p:
                raise DockerError(f"拒絕 -e：{p}；agent 容器不得知道也不得連 docker daemon")
        if flag == "--env-file":
            p = _envfile_problem(value or "")
            if p:
                raise DockerError(f"拒絕 {p}")
        if flag in ("-v", "--volume", "--mount"):
            for src, is_bind in _mount_sources(flag, value):
                if is_bind and not src.startswith("/"):
                    raise DockerError(f"拒絕掛載：bind 的來源必須是絕對路徑（{src}）；agent 容器不得取得 docker socket，相對路徑無法確認")
                why = _bind_problem(src, socks)
                if why:
                    raise DockerError(f"拒絕掛載：{why}。agent 容器永遠不得取得 docker socket")
