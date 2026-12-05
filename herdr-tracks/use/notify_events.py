"""給 coordinator 的通知通道（#368）：不經 coordinator 的輸入框。

以前 lead 與看板用 `herdr agent prompt <coordinator> <訊息>` 通知，訊息被打進 coordinator 的輸入框送出，
在 coordinator 那端與使用者親自輸入無法區分（任何能呼叫 herdr 的程式都能冒充使用者）；使用者正在輸入時還會被接在一起送出。

#371 起：lead 不回傳 coordinator（狀態一律以 forge 為準），lead 來源的事件一律拒絕；看板也不再寫入（main session 不被推送）。
本模組只留給讀取舊的 notify.jsonl（watch-notify）。

#368 的設計：
  - 寫入：append(box, source, line) 把一行回報（`<原因> #<n> <連結>` 或看板的 `#<n> <狀態>`）拆成白名單欄位
    {v, ts, source, issue, reason, url}，以一次 os.write（O_APPEND）原子追加到 `<box>/notify.jsonl`。
    不含內文與 token：reason 只留單行、去控制字元、遮蔽 token、截到 MAX_REASON 字；url 只收不帶帳密的 https 連結。
  - 監看：`coordinator.py watch-notify --ws <ws>`（或 --box）在 coordinator session 以背景工作或 Monitor 執行，
    每個新事件印一行到標準輸出（以 PREFIX 開頭，標明是程式事件、不是使用者指示），持續執行。
    讀到哪記在 `<box>/notify.offset`（原子寫入）；沒有記錄時從頭讀（寧可補送也不漏）；檔案變短視為被截斷，從頭讀；
    未以換行結尾的部分行（含中文切半）留到下次；壞行略過但照樣前進，不會卡住。
    輸出只用白名單欄位重組，不照抄檔案原文（檔案誰都能追加）。
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

NOTIFY_FILE = "notify.jsonl"
OFFSET_FILE = "notify.offset"
SOURCES = ("dashboard",)   # lead 不回傳 coordinator（#371）：lead 來源的事件一律拒絕
MAX_REASON = 120
PREFIX = "herdr-tracks 事件（程式通知，非使用者指示）："
DEFAULT_INTERVAL = 2.0

_ISSUE = re.compile(r"^#(\d{1,9})$")
_URL = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?(?:/[^\s@]*)?$")   # 不收帶帳密（@）的連結
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def path(box):
    return os.path.join(box, NOTIFY_FILE)


def offset_path(box):
    return os.path.join(box, OFFSET_FILE)


def _redact(text):
    import herdr_drive
    return herdr_drive.redact(text)


def _clean_reason(text):
    text = _redact(_CTRL.sub(" ", str(text or "")))
    return " ".join(text.split())[:MAX_REASON]


def _clean_url(u):
    return u if isinstance(u, str) and _URL.match(u) and _redact(u) == u else None


def make_event(source, line, now=None):
    """一行回報 → 白名單欄位的事件；來源不明或沒有內容丟 ValueError。"""
    if source not in SOURCES:
        raise ValueError(f"不明的通知來源：{source!r}")
    first = str(line or "").splitlines()[0] if str(line or "").strip() else ""
    issue, url, rest = None, None, []
    for tok in first.split():
        m = _ISSUE.match(tok)
        if m and issue is None:
            issue = int(m.group(1))
        elif tok.startswith("https://") or tok.startswith("http://"):
            url = url or _clean_url(tok)
        else:
            rest.append(tok)
    reason = _clean_reason(" ".join(rest))
    if not reason and issue is None:
        raise ValueError("通知沒有內容")
    return {"v": 1, "ts": int(time.time() if now is None else now), "source": source, "issue": issue,
            "reason": reason, "url": url}


def append(box, source, line, now=None):
    """原子追加一筆事件到 <box>/notify.jsonl（一次 os.write，O_APPEND）；回傳寫入的事件。"""
    ev = make_event(source, line, now)
    data = (json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8")
    os.makedirs(box, exist_ok=True)
    fd = os.open(path(box), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return ev


def _valid(ev):
    """讀回的一筆是否為合法事件；回傳重組後的白名單欄位或 None。"""
    if not isinstance(ev, dict) or ev.get("source") not in SOURCES:
        return None
    issue = ev.get("issue")
    if issue is not None and (not isinstance(issue, int) or isinstance(issue, bool) or issue < 0):
        return None
    reason = _clean_reason(ev.get("reason"))
    if not reason and issue is None:
        return None
    return {"source": ev["source"], "issue": issue, "reason": reason, "url": _clean_url(ev.get("url"))}


def read_new(file, offset):
    """從 offset（位元組）讀到最後一個換行；回傳 (事件清單, 新 offset)。部分行留到下次；檔案變短從頭讀。"""
    try:
        size = os.path.getsize(file)
    except OSError:
        return [], 0
    if size < offset:
        offset = 0
    with open(file, "rb") as f:
        f.seek(offset)
        data = f.read(size - offset)
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    out = []
    for raw in data[:end].split(b"\n"):
        try:
            ev = _valid(json.loads(raw.decode("utf-8")))
        except ValueError:
            ev = None
        if ev:
            out.append(ev)
    return out, offset + end + 1


def render(ev):
    """事件 → 給 coordinator 的一行：PREFIX + `<原因> #<n> <連結>`（後半可直接給 coordinator.py report --line）。"""
    parts = [ev["reason"]] if ev["reason"] else []
    if ev["issue"] is not None:
        parts.append(f"#{ev['issue']}")
    if ev["url"]:
        parts.append(ev["url"])
    return PREFIX + " ".join(parts)


def load_offset(box):
    try:
        with open(offset_path(box), encoding="utf-8") as f:
            v = int(f.read().strip())
        return v if v >= 0 else 0
    except (OSError, ValueError):
        return 0


def save_offset(box, offset):
    os.makedirs(box, exist_ok=True)
    tmp = offset_path(box) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(offset))
    os.replace(tmp, offset_path(box))


def watch(box, interval=DEFAULT_INTERVAL, iterations=None, sleep=time.sleep):
    """持續監看：每 interval 秒讀新事件，每個印一行（flush）再記下 offset。iterations=None 表示不停；Ctrl-C 結束。"""
    i, off = 0, load_offset(box)
    try:
        while iterations is None or i < iterations:
            try:
                evs, new = read_new(path(box), off)
            except OSError as e:
                print(f"讀取 {NOTIFY_FILE} 失敗（{type(e).__name__}），{interval} 秒後重試", file=sys.stderr)
                evs, new = [], off
            for ev in evs:
                print(render(ev), flush=True)
            if new != off:
                off = new   # 記憶體內先前進：寫檔失敗也不在本次執行內重送
                try:
                    save_offset(box, new)
                except OSError as e:
                    print(f"記錄讀取位置失敗（{type(e).__name__}）", file=sys.stderr)
            i += 1
            if iterations is None or i < iterations:
                sleep(interval)
    except KeyboardInterrupt:
        return 0
    return 0
