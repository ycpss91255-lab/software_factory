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
import re

ALLOWED_KEYS = ("enabled", "base_image", "extra_packages")
MAX_PACKAGES = 64
DENIED_PACKAGES = ("docker", "docker.io", "docker-ce", "docker-ce-cli", "docker-cli", "podman", "openssh", "openssh-client", "ssh")
IMAGE_RX = re.compile(r"^[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)*(?::[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?"
                      r"(?:@sha256:[0-9a-f]{64})?$")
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
