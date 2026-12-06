#!/usr/bin/env python3
"""issue 與 PR 描述的建立前格式檢查（#228）。唯讀，不連 GitHub。

issue forms 只作用於網頁介面；`gh issue create --body-file` 會繞過它，所以建立前要用這支檢查 body 檔
（lead_run 啟動前、builder 開 PR 前呼叫）。缺必填段落就拒絕並印出範例。

用法：body_lint.py issue <body 檔> [--kind feature|bug|research] [--labels <標籤,…>] [--issue <編號> [--ws <工作區>]]
      body_lint.py pr <body 檔>
既有 issue 豁免（#228、#242）：給 --issue <編號> 與 --ws，編號小於 <ws>/.herdr-tracks/settings/issue_lint_since.json 的門檻（由 init 寫入）就直接通過並註明豁免；
建立前沒有編號，不給 --issue 就一律檢查；沒有設定門檻（或沒給 --ws）＝不豁免並在 stderr 警告，請由 init 設定。
結束碼：0 通過（含豁免）；1 格式錯誤（輸出錯誤與範例）；2 讀不到檔案或設定有誤。

issue 必填：任務目標、內容、Test seams（feature、bug 必填且需符合 `介面｜抓得到：…｜抓不到：…`；research 類免填、有填也不檢查，
research 由 --kind research 或 --labels 含 research 判定）、
驗收標準（feature、bug 需有核取方塊）、相關（需含「上層」與 #編號）。標題接受 `##` 與網頁 forms 渲染的 `###`。
PR 必填：恰好一個 Closes #n，加上 事件、Commit 對照表（需有 SHA）、Test seams、未涵蓋、檢查結果；不得重貼 Red／Green evidence。
所有內文不得含個資。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import pr_gates  # noqa: E402
import seams  # noqa: E402

TEMPLATES = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow", "templates")
KINDS = ("feature", "bug", "research")
ISSUE_SECTIONS = ("任務目標", "內容", "Test seams", "驗收標準", "相關")
EMPTY = re.compile(r"^(?:_no response_|無|n/?a|todo|tbd)?$", re.I)


def _section(text, title):
    m = re.search(r"^#{2,3}\s*" + re.escape(title) + r"\s*$(.*?)(?=^#{2,3}\s|\Z)", text, re.S | re.M)
    if not m:
        return None
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip()
    return body


def _sections(text, titles):
    """text 中屬於 titles 的段落 {標題: 原文內容}；同一標題取第一個。"""
    out = {}
    for t in titles:
        m = re.search(r"^#{2,3}\s*" + re.escape(t) + r"\s*$(.*?)(?=^#{2,3}\s|\Z)", text, re.S | re.M)
        if m:
            out[t] = m.group(1)
    return out


def with_supplements(body, comments, titles=ISSUE_SECTIONS):
    """issue 內文加上追加留言補充的段落（#312）：內文建立後不編輯，缺漏以留言補。
    留言中標題屬於 titles 的段落取代內文的同名段落（內文沒有就附加在後）；多則留言時較新的為準，其他標題不採用。
    呼叫端負責只傳信任作者（lead、admin）的留言。"""
    text = body or ""
    for c in comments or ():
        for t, content in _sections(str(c or ""), titles).items():
            block = f"## {t}\n{content.strip()}\n\n"
            rx = re.compile(r"^#{2,3}\s*" + re.escape(t) + r"\s*$.*?(?=^#{2,3}\s|\Z)", re.S | re.M)
            if rx.search(text):
                text = rx.sub(lambda _m: block, text, count=1)
            else:
                text = text.rstrip("\n") + "\n\n" + block
    return text


def _privacy(text):
    hits = [n for n, rx in pr_gates.PRIVACY.items() if rx.search(text)]
    return ["含個資：" + "、".join(hits)] if hits else []


# 既有 issue 豁免（#228、#242）：編號小於 issue_lint_since 的 issue 不套用 Test seams 檢查與 issue 格式閘門。
# 門檻由 init 依 repo 當時最大的 issue／PR 編號加一寫入 <ws>/.herdr-tracks/settings/issue_lint_since.json（引導式設定，使用者確認）；
# 程式內沒有預設門檻：缺設定＝不豁免（lead 與 body_lint 都會警告）。agent 不得改該檔（政策 deny_write 擋 <ws>/.herdr-tracks）。
SETTING_KEY = "issue_lint_since"
MISSING_WARNING = ("未設定 issue_lint_since：沒有任何既有 issue 被豁免，所有 issue 都套用 Test seams 與格式檢查。"
                   "門檻只能由 init 引導式設定寫入，請使用者在終端機執行 python3 -I herdr-tracks/init/guided.py --ws <ws> 回答")


def validate_since(raw):
    """門檻字串（init 引導式題目的驗證函式）：必須是 >= 1 的十進位整數；回傳正規化字串（設定檔的 value 一律存字串）。"""
    v = raw.strip() if isinstance(raw, str) else ""
    if not v.isascii() or not v.isdecimal() or int(v) < 1:
        raise ValueError(f"issue_lint_since 必須是 >= 1 的整數：{raw!r}")
    return str(int(v))


def settings_file(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", SETTING_KEY + ".json")


def issue_lint_since(ws):
    """讀 <ws>/.herdr-tracks/settings/issue_lint_since.json 的門檻；檔案不存在回 None（缺設定＝不豁免）。
    內容不合格（非 {key, value}、值不是 >= 1 的整數）丟 ValueError，不當成缺設定放行。"""
    if not ws:
        return None
    path = settings_file(ws)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("key") != SETTING_KEY or not isinstance(d.get("value"), str):
            raise ValueError("內容不是 {key, value} 物件")
        return int(validate_since(d["value"]))
    except (OSError, ValueError) as e:
        raise ValueError(f"{path} 無法使用：{e}") from e


def is_exempt(number, since):
    """既有 issue 豁免的唯一判斷（lead 的 Test seams 與格式檢查、body_lint CLI 共用）：編號小於門檻才豁免。
    沒有編號（建立前）或沒有門檻（缺設定）一律不豁免；等於門檻照常檢查。"""
    return number is not None and since is not None and number < since


def legacy_config_problem(cfg):
    """舊版把門檻放在設定檔 [gates] issue_lint_since；現在只認 init 寫入的設定，舊鍵一律拒絕（回傳說明，沒有舊鍵回 None）。"""
    if isinstance(cfg, dict) and isinstance(cfg.get("gates"), dict) and "issue_lint_since" in cfg["gates"]:
        return ("設定檔的 [gates] issue_lint_since 已不再使用：門檻改由 init 寫入 <ws>/.herdr-tracks/settings/，agent 不得自行修改。"
                "請移除該設定，並請使用者執行 python3 -I herdr-tracks/init/guided.py --ws <ws> 回答")
    return None


def kind_from_labels(labels, default="feature"):
    """issue 的標籤含 research 就是研究類（Test seams 免填）；否則沿用 default（feature 或 bug）。"""
    return "research" if "research" in (labels or ()) else default


def check_issue(text, kind="feature"):
    if kind not in KINDS:
        raise ValueError(f"未知的 issue 種類：{kind!r}（可用：{', '.join(KINDS)}）")
    errs = []
    for title in ISSUE_SECTIONS:
        if kind == "research" and title == "Test seams":
            continue   # research 類不改行為，Test seams 免填；有填也不檢查格式
        body = _section(text, title)
        if body is None:
            errs.append(f"缺少「## {title}」段落")
        elif not body or re.fullmatch(r"_no response_", body, re.I):
            errs.append(f"「{title}」段落是空的")
    seam = _section(text, "Test seams")
    if seam and kind != "research":
        _, serrs = seams.parse_seams(text)
        errs += [f"Test seams：{e}（格式：介面｜抓得到：…｜抓不到：…）" for e in serrs]
    acc = _section(text, "驗收標準")
    if acc and kind != "research" and not re.search(r"^\s*[-*]\s*\[[ xX]\]", acc, re.M):
        errs.append("驗收標準需要至少一個核取方塊（- [ ] …）")
    rel = _section(text, "相關")
    if rel and not re.search(r"上層[：:]\s*#\d+", rel):
        errs.append("相關需要寫上層 issue，例如「上層：#141」")
    return errs + _privacy(text)


def check_pr(text):
    errs = []
    ids = sorted(set(pr_gates.CLOSES_RX.findall(text)))
    if len(ids) != 1:
        errs.append(f"需要恰好一個 Closes #n（目前 {len(ids)} 個）")
    for title in pr_gates.DESC_SECTIONS:
        if not (pr_gates._section(text, title) or "").strip():
            errs.append(f"缺少或為空的段落：## {title}")
    table = pr_gates._section(text, "Commit 對照表")
    if table and not pr_gates.SHA_TOKEN.search(table):
        errs.append("Commit 對照表需要列出 commit SHA（紅／綠／整理）")
    if pr_gates.EVIDENCE_HEAD_RX.search(text):
        errs.append("描述不重貼測試證據（## Red evidence／## Green evidence）；證據在 commit 訊息，補充用留言")
    return errs + _privacy(text)


def _example(mode):
    name = "issue.md" if mode == "issue" else "pr.md"
    try:
        with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "(範本不存在：.agents/skills/tdd-workflow/templates/" + name + ")"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("issue", "pr"))
    ap.add_argument("file")
    ap.add_argument("--kind", default="feature", choices=KINDS)
    ap.add_argument("--issue", type=int, help="既有 issue 的編號（mode 為 issue）：小於 issue_lint_since 就豁免；建立前沒有編號就不要給")
    ap.add_argument("--ws", help="<name>_ws 工作區根，讀 init 寫入的 issue_lint_since；沒給或沒設定就不豁免並警告")
    ap.add_argument("--labels", default="", help="issue 的標籤（逗號分隔）；含 research 就視為研究類，Test seams 免填")
    a = ap.parse_args(argv)
    if a.mode == "issue" and a.issue is not None:
        try:
            since = issue_lint_since(a.ws)
        except ValueError as e:
            print(f"設定有誤：{e}", file=sys.stderr)
            return 2
        if since is None:
            print("警告：" + MISSING_WARNING, file=sys.stderr)
        elif is_exempt(a.issue, since):
            print(f"✓ 既有 issue #{a.issue}：編號小於 issue_lint_since（{since}），豁免格式與 Test seams 檢查")
            return 0
    try:
        with open(a.file, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        print(f"讀不到 {a.file}：{e}", file=sys.stderr)
        return 2
    kind = kind_from_labels([x.strip() for x in a.labels.split(",") if x.strip()], a.kind)
    errs = check_issue(text, kind) if a.mode == "issue" else check_pr(text)
    if not errs:
        return 0
    print(f"✗ {a.mode} 描述格式不符：")
    for e in errs:
        print(f"    - {e}")
    print("\n範例（.agents/skills/tdd-workflow/templates/%s）：\n" % ("issue.md" if a.mode == "issue" else "pr.md"))
    print(_example(a.mode))
    return 1


if __name__ == "__main__":
    sys.exit(main())
