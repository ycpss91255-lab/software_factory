#!/usr/bin/env python3
__doc__ = """commit 訊息格式檢查（#226）：紅、綠、整理三種 commit 的主旨與必填本文，證據記錄在 commit 訊息。唯讀。

  紅：  test(<範圍>): red — <行為>（#n）；本文：指令、失敗輸出摘要、為何因預期原因失敗、對應 seam
  綠：  feat|fix(<範圍>): <行為>（#n）；本文：指令、通過輸出、Red: <紅 commit SHA>
  整理：refactor(<範圍>): （REFACTOR）<整理>（#n）；本文：指令、整理前後測試、未改行為與測試檔、Green: <綠 commit SHA>
  其他：主旨要有 issue 引用（#n）。含 Red: 行的 commit 視為綠（例如文件的綠 commit）。
所有訊息不得含個資（與 pr_gates 同一組規則）。以 # 開頭的行是 git 的註解行，不檢查。

用法：commit_lint.py <訊息檔>                       可直接作 commit-msg hook（見 .agents/skills/tdd-workflow/templates/commit-msg.sh）
      commit_lint.py --repo <目錄> --range <base>..<head>   逐一檢查範圍內的 commit（不含 merge）
結束碼：0 通過；1 有錯誤（輸出錯誤與範例）。範本見 .agents/skills/tdd-workflow/templates/commit-*.txt。
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402
import single_issue  # noqa: E402
import target  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pr_gates import PRIVACY  # noqa: E402
import red_message  # noqa: E402

COMMIT_LINT_SINCE_VERSION = 2
FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")
SHA_LINE = r"[0-9a-f]{7,40}"
RED_SUBJECT = re.compile(r"^test\([^)]+\): red\s+[—-]\s+\S")
PREMISE_SUBJECT = re.compile(r"^test\([^)]+\): premise\s+[—-]\s+\S")
WRITER_KINDS = ("red", "premise")
REFACTOR_SUBJECT = re.compile(r"^refactor(?:\([^)]+\))?: [（(]REFACTOR[）)]\S")
GREEN_SUBJECT = re.compile(r"^(?:feat|fix|perf)(?:\([^)]+\))?:\s+\S")
ISSUE_REF = re.compile(r"[（(]#(\d+)[)）]")
RED_REF = re.compile(r"^Red:\s*(" + SHA_LINE + r")\s*$", re.M)
GREEN_REF = re.compile(r"^Green:\s*(" + SHA_LINE + r")\s*$", re.M)
SECTIONS = {
    "premise": ("原因",),
    "red": ("指令", "失敗輸出摘要", "為何因預期原因失敗", "對應 seam"),
    "green": ("指令", "通過輸出"),
    "refactor": ("指令", "整理前後測試", "未改行為與測試檔"),
}
EXAMPLE = {
    "premise": "test(<範圍>): premise — <調整>（#n）\n\n原因：<修改或刪除測試的理由>",
    "red": "test(<範圍>): red — <行為>（#n）\n\n指令：\n  python3 -I -m unittest discover -s tests -p test_x.py\n\n"
           "失敗輸出摘要：\n  FAIL: test_add\n  <已遮蔽的失敗輸出>\n\n為何因預期原因失敗：\n  <說明>\n\n對應 seam：<介面>",
    "green": "fix(<範圍>): <行為>（#n）\n\n指令：\n  <同一個指令>\n\n通過輸出：\n  <通過輸出>\n\nRed: <紅 commit 的 SHA>",
    "refactor": "refactor(<範圍>): （REFACTOR）<整理>（#n）\n\n指令：\n  <整理前後都跑的指令>\n\n整理前後測試：\n  <整理前綠、整理後綠>\n\n"
                "未改行為與測試檔：\n  <確認>\n\nGreen: <綠 commit 的 SHA>",
    "other": "<type>(<範圍>): <說明>（#n）",
}


def _clean(message):
    return "\n".join(ln for ln in message.splitlines() if not ln.startswith("#")).strip("\n")


def _subject(message):
    for ln in _clean(message).splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def kind(message):
    text = _clean(message)
    s = _subject(text)
    if RED_SUBJECT.match(s):
        return "red"
    if PREMISE_SUBJECT.match(s):
        return "premise"
    if "（REFACTOR）" in s or "(REFACTOR)" in s:
        return "refactor"
    if RED_REF.search(text) or GREEN_SUBJECT.match(s):
        return "green"
    return "other"


def _section_text(text, name):
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^" + re.escape(name) + r"[：:]\s*(.*)$", ln)
        if m:
            parts = [m.group(1)]
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    break
                parts.append(nxt)
            return " ".join(p.strip() for p in parts).strip()
    return None


def _replay_errors(text):
    errs = []
    if _section_text(text, red_message.COMMAND):
        try:
            red_message.replay_commands(text)
        except ValueError as e:
            errs.append(f"accept.py --replay 無法重跑這個紅燈：{e}")
    if _section_text(text, red_message.SUMMARY) and not red_message.summary_names(text):
        errs.append("失敗輸出摘要缺少含測試名稱的結果行，Python 請貼上 FAIL: test_add、ERROR: test_add 或 pytest 的 FAILED／ERROR 行")
    return errs


def read_upgrade_snapshot():
    ws = Path.cwd()
    snapshot = ws / ".herdr-tracks/settings/commit_lint_since.json"
    try:
        data = json.loads(snapshot.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "未設定起算點"
    except (OSError, ValueError, RecursionError):
        return None, "無法讀取或解析起算點"
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != COMMIT_LINT_SINCE_VERSION:
        return None, "起算點版本無效，請更新"
    tips = data.get("shas")
    if not isinstance(tips, list) or not all(isinstance(t, str) and FULL_SHA.fullmatch(t) for t in tips):
        return None, "起算點 SHA 清單格式錯誤"
    return data, ""


def _before_upgrade(sha):
    data, reason = read_upgrade_snapshot()
    if data is None:
        return False, reason
    tips = data["shas"]
    ws = Path.cwd()
    if not isinstance(sha, str) or not FULL_SHA.fullmatch(sha):
        return False, "提交 SHA 無效"
    try:
        repo = target.path(ws)
    except (OSError, ValueError):
        return False, "無法讀取目標目錄設定"
    reason = "找不到可比對的起算點 SHA"
    for tip in tips:
        result = bounded_run.capture(["git", "--no-replace-objects", "-C", repo,
                                      "merge-base", "--is-ancestor", sha, tip])
        if result.returncode == 0:
            return True, ""
        if result.returncode == 1:
            reason = ""
    return False, reason


def check(message, *, sha=None):
    text = _clean(message)
    s = _subject(text)
    if not s or s.startswith(("Merge ", "Revert ")):
        return []
    errs = []
    k = kind(text)
    if not ISSUE_REF.search(s):
        errs.append("主旨缺 issue 引用，例如（#7）")
    if k == "red" and not RED_SUBJECT.match(s):
        errs.append("紅 commit 主旨格式：test(<範圍>): red — <行為>（#n）")
    if k == "refactor" and not REFACTOR_SUBJECT.match(s):
        errs.append("整理 commit 主旨格式：refactor(<範圍>): （REFACTOR）<整理>（#n）")
    if k == "green" and not GREEN_SUBJECT.match(s) and not RED_REF.search(text):
        errs.append("綠 commit 主旨格式：feat|fix(<範圍>): <行為>（#n）")
    for name in SECTIONS.get(k, ()):
        if not _section_text(text, name):
            errs.append(f"{k} commit 本文缺必填段落「{name}：」或內容為空")
    if k == "red":
        replay = _replay_errors(text)
        if replay and sha is not None:
            exempt, reason = _before_upgrade(sha)
            if exempt:
                replay = []
            elif reason:
                replay.append(reason)
        errs += replay
    if k == "premise" and (RED_REF.search(text) or GREEN_REF.search(text)):
        errs.append("測試調整不參與配對，不可帶 Red: 或 Green: 引用")
    if k == "green" and not RED_REF.search(text):
        errs.append("綠 commit 缺 Red: <紅 commit SHA>（7 到 40 位十六進位）")
    if k == "refactor" and not GREEN_REF.search(text):
        errs.append("整理 commit 缺 Green: <綠 commit SHA>（7 到 40 位十六進位）")
    hits = [n for n, rx in PRIVACY.items() if rx.search(text)]
    if hits:
        errs.append("含個資：" + "、".join(hits))
    return errs


def check_before_push(message):
    errs = check(message)
    text = _clean(message)
    s = _subject(text)
    if s.startswith(("Merge ", "Revert ")):
        return errs
    own = {("", int(number)) for number in ISSUE_REF.findall(s)[-1:]}
    return errs + [f"這行文字會關閉其他 issue：{line}。請改寫，例如拿掉 # 或關鍵字；關閉本題只寫 Closes #n"
                   for line in single_issue.foreign_lines(text, own)]


def root_errors(message, changed):
    from accept import hint_options
    try:
        commands = red_message.replay_commands(_clean(message))
    except ValueError:
        return []
    errs = []
    for line, (where, _, argv) in commands:
        found = hint_options(argv)
        if not found:
            continue
        start = os.path.normpath(os.path.join(where, found[0]["start"]))
        pattern = found[0].get("pattern", "test*.py")
        if any((start == "." or path.startswith(start + "/")) and fnmatch.fnmatchcase(os.path.basename(path), pattern)
               for path in changed):
            continue
        tests = [path for path in changed if fnmatch.fnmatchcase(os.path.basename(path), "test*.py")]
        fixes = [shlex.join(["python3", "-I", "-m", "unittest", "discover", "-s", os.path.dirname(path) or ".",
                             "-p", os.path.basename(path)]) for path in tests]
        errs.append(f"從 repo 根目錄執行「{line}」，{start} 下找不到本次修改且符合 {pattern} 的測試檔。"
                    + (f"正確寫法：{'；'.join(fixes)}" if fixes else "請改為本次修改的測試檔所在目錄") + "（#798）")
    return errs


def _changed_files(repo, sha):
    out = bounded_run.run(["git", "-C", repo, "diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "--no-renames",
                          "--diff-filter=d", "-z", sha], capture_output=True, text=True, check=True).stdout
    return [path for path in out.split("\0") if path]


def _report(label, message, errs):
    k = kind(message)
    print(f"✗ {label}（{k}）")
    for e in errs:
        print(f"    - {e}")
    print("  範例：\n" + "\n".join("    " + ln for ln in EXAMPLE[k].splitlines()))


def check_range(repo, rng):
    out = bounded_run.run(["git", "-C", repo, "log", "--no-merges", "--reverse", "--format=%H%x1f%B%x1e", rng],
                         capture_output=True, text=True, check=True).stdout
    bad = []
    for rec in out.split("\x1e"):
        if not rec.strip():
            continue
        sha, _, msg = rec.strip("\n").partition("\x1f")
        errs = check_before_push(msg)
        if kind(msg) == "red":
            errs += root_errors(msg, _changed_files(repo, sha.strip()))
        if errs:
            bad.append((sha.strip(), msg, errs))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", nargs="?", help="commit 訊息檔（commit-msg hook 的 $1）")
    ap.add_argument("--repo", default=os.getcwd())
    ap.add_argument("--range", help="<base>..<head>")
    a = ap.parse_args(argv)
    if a.range:
        bad = check_range(a.repo, a.range)
        for sha, msg, errs in bad:
            _report(sha[:7] + " " + _subject(msg), msg, errs)
        if not bad:
            print("✓ 範圍內所有 commit 訊息格式正確")
        return 1 if bad else 0
    if not a.file:
        ap.error("需要訊息檔或 --range")
    with open(a.file, encoding="utf-8") as f:
        msg = f.read()
    errs = check_before_push(msg)
    if errs:
        _report(_subject(msg) or "(空訊息)", msg, errs)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except bounded_run.CommandTimeout as e:
        sys.exit(str(e))
