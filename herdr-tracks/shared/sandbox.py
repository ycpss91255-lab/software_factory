"""docker 沙箱的設定與預檢（#280，上層 #154）：設定檔 [sandbox] 區段、預檢、rootless 同意記錄。

設定（預設全部關閉，沒寫就是沒有沙箱，既有流程不受影響）：
  [sandbox]
  enabled        = false     # 預設 false；true 才做預檢
  base_image     = ""        # repo 自己的 devel stage 建出的本機映像（例：proj:devel）；enabled = true 時必填
  extra_packages = []        # 外包一層時額外安裝的套件名稱（不含 docker、ssh）
未知鍵與型別錯誤一律拒絕（丟 ValueError）。這同時是兩條硬規則的強制點：沒有任何掛載、socket、環境變數的鍵，
agent 容器因此不可能經由設定取得 docker socket；沒有 memory／cpus／pids 之類的鍵，也沒有資源上限預設值（共用 host 資源）。
本模組不啟動任何行程：docker 一律經 dockerenv.call（內有 socket 守門）。
"""
import json
import os
import re
import secrets
import shutil
import sys
import tempfile

import dockerenv

ALLOWED_KEYS = ("enabled", "base_image", "extra_packages")
MAX_PACKAGES = 64
DENIED_PACKAGES = ("docker", "docker.io", "docker-ce", "docker-ce-cli", "docker-cli", "podman", "openssh", "openssh-client", "ssh")
IMAGE_RX = re.compile(r"^[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)*(?::[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?"
                      r"(?:@sha256:[0-9a-f]{64})?$")
SANDBOX_BLOCKED_EXIT = 7            # 預檢失敗的結束碼（與 use 預檢的 6、coordinator 的 5 不同）
CHECK_NAMES = ("devel-dockerfile", "docker", "rootless", "image-libc", "path-consistency")
PACKAGE_RX = re.compile(r"^[a-z0-9][a-z0-9+._-]*(?:=[A-Za-z0-9.+:~_-]+)?$")


def load_config(cfg):
    """設定檔（已解析的 dict）→ {"enabled", "base_image", "extra_packages"}；沒有 [sandbox] 就是全部預設（關閉）。"""
    sec = (cfg or {}).get("sandbox", {})
    if not isinstance(sec, dict):
        raise ValueError("[sandbox] 必須是表格")
    unknown = sorted(k for k in sec if k not in ALLOWED_KEYS)
    if unknown:
        raise ValueError(f"[sandbox] 有不認得的鍵：{'、'.join(map(str, unknown))}。只接受 {'、'.join(ALLOWED_KEYS)}"
                         "（沒有掛載、socket、環境變數或資源上限的設定；agent 容器不取得 docker socket、不設資源上限）")
    enabled = sec.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(f"[sandbox] enabled 必須是 true 或 false：{enabled!r}")
    image = sec.get("base_image", "")
    if not isinstance(image, str):
        raise ValueError(f"[sandbox] base_image 必須是字串：{image!r}")
    if not image.strip():
        image = ""
    if enabled and not image:
        raise ValueError("[sandbox] enabled = true 時必須填 base_image（repo 的 devel stage 建出的本機映像，例：proj:devel）")
    if image and not IMAGE_RX.fullmatch(image):
        raise ValueError(f"[sandbox] base_image 不是合法的映像名稱（小寫、不含空白與選項）：{image!r}")
    pk = sec.get("extra_packages", [])
    if not isinstance(pk, list) or any(not isinstance(p, str) for p in pk):
        raise ValueError("[sandbox] extra_packages 必須是字串清單")
    if len(pk) > MAX_PACKAGES:
        raise ValueError(f"[sandbox] extra_packages 最多 {MAX_PACKAGES} 個")
    for p in pk:
        if not PACKAGE_RX.fullmatch(p):
            raise ValueError(f"[sandbox] extra_packages 的套件名稱不合法（只允許小寫英數與 + . _ -，可帶 =版本）：{p!r}")
        if p.split("=", 1)[0] in DENIED_PACKAGES:
            raise ValueError(f"[sandbox] extra_packages 不得包含 {p.split('=', 1)[0]}：映像不含 docker 與 ssh")
    return {"enabled": enabled, "base_image": image, "extra_packages": tuple(pk)}


# ---- rootless 同意記錄 ----
# 記錄是引導式設定的答案檔（init 互動模式經 TTY 寫入，見 init/init_sandbox.py），內容固定為 {"key", "value"}，
# value 是「non-rootless:<daemon 指紋>」。預檢自己讀這個檔驗證，不信任 init.json 的 done。
CONSENT_KEY = "sandbox_rootless_consent"
PHRASE = "agree-non-rootless"                   # 使用者必須在 TTY 親手輸入的同意詞；Enter、y、yes 都不算
PREFIX = "non-rootless:"
VALUE_RX = re.compile(r"non-rootless:[0-9a-f]{16}")
MAX_RECORD_BYTES = 4096


def consent_path(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", CONSENT_KEY + ".json")


def consent_value(info, env=None):
    """該 daemon 的同意值：前綴加上 daemon 指紋（ID、名稱、資料目錄、DOCKER_HOST）。"""
    return PREFIX + dockerenv.fingerprint(info, env)


def read_consent(ws):
    """唯讀：回傳 (狀態, 說明, 值)；狀態 absent／bad／ok。格式嚴格：一般檔案（非符號連結，路徑上也不得有符號連結）、
    大小有上限、恰好 key 與 value 兩個欄位、key 與 value 格式都要對；任何一處不符都是 bad，不修補、不猜。"""
    path = consent_path(ws)
    if not os.path.lexists(path):
        return "absent", "沒有同意記錄", None
    root = os.path.abspath(ws)
    for part in (os.path.join(root, ".herdr-tracks"), os.path.dirname(path), path):
        if os.path.islink(part):
            return "bad", f"{part} 是符號連結", None
    if not os.path.isfile(path):
        return "bad", "不是一般檔案", None
    try:
        if os.path.getsize(path) > MAX_RECORD_BYTES:
            return "bad", "檔案過大", None
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return "bad", f"無法讀取或解析：{type(e).__name__}", None
    if not isinstance(d, dict) or set(d) != {"key", "value"}:
        return "bad", "內容必須恰好是 key 與 value 兩個欄位的物件", None
    if d["key"] != CONSENT_KEY:
        return "bad", f"key 必須是 {CONSENT_KEY}", None
    if not isinstance(d["value"], str) or not VALUE_RX.fullmatch(d["value"]):
        return "bad", "value 格式不對（應為 non-rootless: 加 16 位十六進位）", None
    return "ok", "", d["value"]


def consent_problem(ws, info, env=None):
    """目前的 docker 是否有有效的同意記錄：有效回 None，否則回原因（含記錄路徑）。"""
    state, why, value = read_consent(ws)
    path = consent_path(ws)
    if state == "absent":
        return f"沒有同意記錄：{path}"
    if state == "bad":
        return f"同意記錄無法使用（{why}）：{path}"
    if value != consent_value(info, env):
        return f"同意記錄與目前的 docker daemon 不符（記錄綁定的是另一個 daemon 或端點，或 daemon 已重建）：{path}"
    return None


def validate_consent_answer(raw, run=None, env=None):
    """init 引導式題目的驗證與正規化：輸入同意詞 → 回傳綁定目前 daemon 的值；已經是儲存格式的值原樣通過（讀回檢查用，不呼叫 docker）。
    其他任何輸入（空字串、y、yes、大小寫不同、多餘文字）都不是同意。rootless 或 docker 連不上不能同意。"""
    v = raw.strip() if isinstance(raw, str) else ""
    if VALUE_RX.fullmatch(v):
        return v
    if v != PHRASE:
        raise ValueError(f"輸入 {PHRASE} 才表示同意（Enter、y、yes 都不算）")
    try:
        info = dockerenv.info(run, env)
    except dockerenv.DockerError as e:
        raise ValueError(f"無法確認目前的 docker daemon，不能記錄同意：{e}") from e
    if dockerenv.is_rootless(info):
        raise ValueError("目前的 docker 是 rootless，不需要同意")
    return consent_value(info, env)


# ---- 預檢 ----
STAGE_RX = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*\S+\s+AS\s+devel\s*(?:#.*)?$", re.I)
SKIP_DIRS = (".git", "node_modules", ".venv", "__pycache__")
MAX_DEPTH = 3
LIBC_SCRIPT = (
    'for f in /lib/ld-musl-* /usr/lib/ld-musl-* /lib/libc.musl-*; do [ -e "$f" ] && { echo musl; exit 0; }; done; '
    'for f in /lib64/ld-linux-* /lib/ld-linux-* /lib/*-linux-gnu/libc.so.6 /usr/lib/*-linux-gnu/libc.so.6 /usr/lib64/libc.so.6 /lib64/libc.so.6; '
    'do [ -e "$f" ] && { echo glibc; exit 0; }; done; echo unknown')
SAFE_RUN = ["run", "--rm", "--pull=never", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--label", "herdr-tracks.preflight=1"]
INIT_CMD = "python3 -I herdr-tracks/init/init.py --ws {ws} --config <設定檔>"


def find_devel_dockerfile(src):
    """在 src（repo 的預設分支檢出）找含 `FROM … AS devel` 的 Dockerfile；最多往下 3 層，略過 .git 等目錄。找不到回 None。"""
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
    problems = [f"{c['name']}：{c['detail']}" for c in failed]
    hint = "" if not failed else (
        "沙箱已啟用但預檢未通過：不降級為無沙箱，也不啟動任何 agent。" + "；".join(f"{c['name']} 修正：{c['fix']}" for c in failed) +
        "。若暫時不要沙箱，由使用者自行把設定檔的 [sandbox] enabled 改回 false（agent 不得代改設定與同意記錄）")
    return {"enabled": conf["enabled"], "skipped": False, "ok": not failed, "checks": checks, "problems": problems,
            "warnings": warnings, "hint": hint}


def _image_libc(run, image, env):
    rc, out, err = dockerenv.call(run, [*SAFE_RUN, "--entrypoint", "sh", image, "-c", LIBC_SCRIPT], env)
    lines = (out or "").strip().splitlines()
    libc = lines[-1].strip() if lines else ""
    if rc == 125 or "Unable to find image" in (err or ""):
        return _check("image-libc", False, f"映像 {image} 不在本機（預檢不拉取映像，也不建置）",
                      "先在本機建置 repo 的 devel stage 並標成 base_image 的名稱，再重試")
    if rc == 0 and libc == "glibc":
        return _check("image-libc", True, f"映像 {image} 的基底是 glibc")
    if rc == 0 and libc == "musl":
        return _check("image-libc", False,
                      f"映像 {image} 的基底是 musl（例如 Alpine）；claude 與 agy 是動態連結 glibc 的執行檔，在 musl 上跑不起來。"
                      "不要求 base 改基底，但這個 repo 目前不能啟用沙箱",
                      "改用 glibc 基底（Debian、Ubuntu 等）的 devel 映像，或把 [sandbox] enabled 設回 false")
    return _check("image-libc", False, f"無法判定映像 {image} 的 libc（結束碼 {rc}，輸出 {libc or '空'}；映像可能沒有 sh）",
                  "確認映像含 /bin/sh 與標準 C 函式庫檔案，或把 [sandbox] enabled 設回 false")


def _path_probe(run, image, ws, env):
    """在 <ws>/.box 寫一個隨機探針檔，唯讀掛進拋棄式容器讀回：daemon 看到的路徑和工作環境不一致時（遠端或不同命名空間的 daemon），
    root daemon 常見是靜默建出空目錄，這裡讀不回探針就判失敗。"""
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
        return _check("path-consistency", False, f"無法建立探針檔：{type(e).__name__}", f"確認 {box} 可寫")
    finally:
        if probe_dir:
            shutil.rmtree(probe_dir, ignore_errors=True)
    if rc == 0 and out.strip() == nonce:
        return _check("path-consistency", True, "daemon 與工作環境的路徑一致（掛載後讀回探針檔）")
    return _check("path-consistency", False,
                  "daemon 看不到工作環境的這個路徑：掛載後讀不回探針檔，root daemon 常見是靜默掛成空目錄，agent 會看到空目錄而不是 worktree",
                  "確認 docker 與工作環境在同一台機器、同一個檔案系統命名空間（DOCKER_HOST、遠端 daemon、WSL 與 Windows 路徑）；路徑必須一致")


def _preflight(conf, ws, run, env):
    checks, warnings = [], []
    found = find_devel_dockerfile(os.path.join(ws, "src"))
    checks.append(_check("devel-dockerfile", bool(found),
                         f"找到含 devel stage 的 Dockerfile：{found}" if found else f"{os.path.join(ws, 'src')} 下找不到含 `FROM … AS devel` 的 Dockerfile："
                         "沙箱只適用於 repo 自己有 docker 環境（devel stage）者",
                         "確認 repo 有 devel stage 的 Dockerfile 並已在 src 的預設分支，或把 [sandbox] enabled 設回 false"))
    try:
        info = dockerenv.info(run, env)
    except dockerenv.DockerError as e:
        checks.append(_check("docker", False, str(e), "確認 docker 已安裝、daemon 在執行且目前使用者連得上（docker info）"))
        return _result(conf, checks, warnings)
    checks.append(_check("docker", True, "docker 可連"))
    if dockerenv.is_rootless(info):
        checks.append(_check("rootless", True, "docker 是 rootless"))
    else:
        warnings.append("docker 不是 rootless：agent 容器背後是 root daemon，容器逃逸一次就等於整台機器；必須使用者在 init 互動模式明確同意")
        why = consent_problem(ws, info, env)
        checks.append(_check("rootless", why is None, "docker 不是 rootless，使用者已同意（同意記錄與目前 daemon 相符）" if why is None else why,
                             "請使用者在終端機自行執行 " + INIT_CMD.format(ws=ws) + "（互動模式，輸入 " + PHRASE +
                             "）；改成 rootless docker 則不需要同意；agent 不得代為同意或寫記錄"))
    if not all(c["ok"] for c in checks):
        return _result(conf, checks, warnings)       # 前面任何一項失敗，不在 daemon 上跑任何容器
    checks.append(_image_libc(run, conf["base_image"], env))
    if checks[-1]["ok"]:
        checks.append(_path_probe(run, conf["base_image"], ws, env))
    return _result(conf, checks, warnings)


def preflight(cfg, ws, run=None, env=None):
    """沙箱預檢。設定檔有誤丟 ValueError；沒啟用就回 {skipped: True, ok: True}，不呼叫 docker、不寫任何東西。
    已啟用時任何失敗（含預檢本身出錯）都是 ok = False，沒有任何參數或環境變數可以略過或降級。
    run 與 env 只供測試注入（假 docker、固定環境）。"""
    conf = load_config(cfg)
    if not conf["enabled"]:
        return {"enabled": False, "skipped": True, "ok": True, "checks": [], "problems": [], "warnings": [], "hint": ""}
    try:
        return _preflight(conf, ws, run, env)
    except Exception as e:  # noqa: BLE001  fail-closed：預檢本身出錯不得放行
        return _result(conf, [_check("preflight", False, f"預檢無法完成：{type(e).__name__}: {e}", "修正後重試")], [])


def gate(cfg, ws, run=None, err=None):
    """啟動入口（lead_run、coordinator dispatch）的唯一呼叫點：回傳 (None, result) 放行，或 (SANDBOX_BLOCKED_EXIT, result) 擋下；
    警告（例如非 rootless）印到 err（預設 stderr）。設定錯誤丟 ValueError，由呼叫端回報為設定錯誤。"""
    res = preflight(cfg, ws, run=run)
    for w in res["warnings"]:
        print(f"警告：{w}", file=err or sys.stderr)
    return (None if res["ok"] else SANDBOX_BLOCKED_EXIT), res


def blocked_payload(res, issue=None):
    """擋下時印在 stdout 的 JSON（各入口共用，格式固定）。"""
    out = {"status": "sandbox-preflight-failed", "error": "沙箱預檢失敗，不啟動 issue team、不降級為無沙箱：" + "；".join(res["problems"]),
           "problems": res["problems"], "checks": [c for c in res["checks"] if not c["ok"]], "hint": res["hint"]}
    if issue is not None:
        out["blocked"] = issue
    return out
