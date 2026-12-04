#!/usr/bin/env python3
"""issue 與 PR 描述的建立前格式檢查（#228）。唯讀，不連 GitHub。

issue forms 只作用於網頁介面；`gh issue create --body-file` 會繞過它，所以建立前要用這支檢查 body 檔
（lead_run 啟動前、builder 開 PR 前呼叫）。缺必填段落就拒絕並印出範例。

用法：body_lint.py issue <body 檔> [--kind feature|bug|research] [--labels <標籤,…>] [--issue <編號> [--config <設定檔>]]
      body_lint.py pr <body 檔>
既有 issue 豁免：給 --issue <編號> 且編號小於設定檔 [gates] issue_lint_since（預設 231）就直接通過並註明豁免；建立前沒有編號，不給 --issue 就一律檢查。
結束碼：0 通過（含豁免）；1 格式錯誤（輸出錯誤與範例）；2 讀不到檔案或設定檔有誤。

issue 必填：任務目標、內容、Test seams（feature、bug 必填且需符合 `介面｜抓得到：…｜抓不到：…`；research 類免填、有填也不檢查，
research 由 --kind research 或 --labels 含 research 判定）、
驗收標準（feature、bug 需有核取方塊）、相關（需含「上層」與 #編號）。標題接受 `##` 與網頁 forms 渲染的 `###`。
PR 必填：恰好一個 Closes #n，加上 事件、Commit 對照表（需有 SHA）、Test seams、未涵蓋、檢查結果；不得重貼 Red／Green evidence。
所有內文不得含個資。
"""
import argparse
import os
import re
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import pr_gates  # noqa: E402
import seams  # noqa: E402

TEMPLATES = os.path.join(HERE, "..", "skill", "templates")
KINDS = ("feature", "bug", "research")
ISSUE_SECTIONS = ("任務目標", "內容", "Test seams", "驗收標準", "相關")
EMPTY = re.compile(r"^(?:_no response_|無|n/?a|todo|tbd)?$", re.I)


def _section(text, title):
    m = re.search(r"^#{2,3}\s*" + re.escape(title) + r"\s*$(.*?)(?=^#{2,3}\s|\Z)", text, re.S | re.M)
    if not m:
        return None
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip()
    return body


def _privacy(text):
    hits = [n for n, rx in pr_gates.PRIVACY.items() if rx.search(text)]
    return ["含個資：" + "、".join(hits)] if hits else []


# 既有 issue 豁免：編號小於 [gates] issue_lint_since 的 issue 不套用 issue 格式閘門。
# 預設 231 = 本閘門（#228、PR #230）建立時 repo 最大的 issue／PR 編號 230 加 1；其他 repo 請在設定檔自行指定。
DEFAULT_ISSUE_LINT_SINCE = 231


def issue_lint_since(cfg):
    """設定檔（已解析的 dict）的 [gates] issue_lint_since；沒設用預設。必須是 >= 1 的整數，否則丟 ValueError。"""
    v = (cfg.get("gates") or {}).get("issue_lint_since", DEFAULT_ISSUE_LINT_SINCE)
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValueError(f"[gates] issue_lint_since 必須是 >= 1 的整數：{v!r}")
    return v


def is_exempt(number, cfg):
    """既有 issue（編號小於 issue_lint_since）豁免；沒有編號（建立前）一律檢查。"""
    return number is not None and number < issue_lint_since(cfg)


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
        return "(範本不存在：skill/templates/" + name + ")"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("issue", "pr"))
    ap.add_argument("file")
    ap.add_argument("--kind", default="feature", choices=KINDS)
    ap.add_argument("--issue", type=int, help="既有 issue 的編號（mode 為 issue）：小於 [gates] issue_lint_since 就豁免；建立前沒有編號就不要給")
    ap.add_argument("--config", help="herdr-tracks 設定檔，讀 [gates] issue_lint_since；沒給用預設")
    ap.add_argument("--labels", default="", help="issue 的標籤（逗號分隔）；含 research 就視為研究類，Test seams 免填")
    a = ap.parse_args(argv)
    if a.mode == "issue" and a.issue is not None:
        cfg = {}
        try:
            if a.config:
                with open(a.config, "rb") as f:
                    cfg = tomllib.load(f)
            if is_exempt(a.issue, cfg):
                print(f"✓ 既有 issue #{a.issue}：編號小於 issue_lint_since（{issue_lint_since(cfg)}），豁免格式檢查")
                return 0
        except (OSError, ValueError) as e:   # tomllib.TOMLDecodeError 是 ValueError 的子類別
            print(f"設定檔有誤（{a.config}）：{e}", file=sys.stderr)
            return 2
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
    print("\n範例（skill/templates/%s）：\n" % ("issue.md" if a.mode == "issue" else "pr.md"))
    print(_example(a.mode))
    return 1


if __name__ == "__main__":
    sys.exit(main())
