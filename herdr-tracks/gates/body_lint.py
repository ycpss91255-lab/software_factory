#!/usr/bin/env python3
__doc__ = """issue 與 PR 描述的建立前格式檢查（#228）。唯讀，不連 GitHub。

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
import tomllib
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import pr_gates  # noqa: E402
import seams  # noqa: E402
import tool_paths  # noqa: E402
from evidence import COMMAND, FILE_LINE, HEADING, check_comment as check_evidence, markdown_blocks  # noqa: E402, F401

TEMPLATES = os.path.join(tool_paths.skills_dir(), "tdd-workflow", "templates")
KINDS = ("feature", "bug", "research")
ISSUE_SECTIONS = ("任務目標", "內容", "Test seams", "驗收標準", "相關")
REPAIR_SECTIONS = ("Root cause", "最小範例")
EMPTY = re.compile(r"^(?:_no response_|無|n/?a|todo|tbd)?$", re.I)


def _sections(text, titles):
    spans = {}
    current = None
    for start, end, line, code in markdown_blocks(text):
        if code:
            continue
        heading = HEADING.match(line)
        if not heading:
            continue
        if current:
            spans.setdefault(current, (begin, content, start))
        title = heading[1].strip()
        current = title if title in titles else None
        begin, content = start, end
    if current:
        spans.setdefault(current, (begin, content, len(text)))
    return spans


def _section(text, title):
    span = _sections(text, (title,)).get(title)
    if span is None:
        return None
    _, start, end = span
    return re.sub(r"<!--.*?-->", "", text[start:end], flags=re.S).strip()


def with_supplements(body, comments, titles=ISSUE_SECTIONS + REPAIR_SECTIONS):
    text = body or ""
    for comment in comments or ():
        source = str(comment or "")
        for title, (_, start, end) in _sections(source, titles).items():
            block = f"## {title}\n{source[start:end].strip()}\n\n"
            span = _sections(text, (title,)).get(title)
            if span:
                text = text[:span[0]] + block + text[span[2]:]
            else:
                text = text.rstrip("\n") + "\n\n" + block
    return text


def _privacy(text):
    hits = [n for n, rx in pr_gates.PRIVACY.items() if rx.search(text)]
    return ["含個資：" + "、".join(hits)] if hits else []


SETTING_KEY = "issue_lint_since"
MISSING_WARNING = (f"未設定 issue_lint_since：沒有任何既有 issue 被豁免，所有 issue 都套用 Test seams 與格式檢查。"
                   f"門檻只能由 init 引導式設定寫入，請使用者在終端機執行 python3 -I {tool_paths.init_tool('guided.py')} --ws <ws> 回答")


def validate_since(raw):
    v = raw.strip() if isinstance(raw, str) else ""
    if not v.isascii() or not v.isdecimal() or int(v) < 1:
        raise ValueError(f"issue_lint_since 必須是 >= 1 的整數：{raw!r}")
    return str(int(v))


def settings_file(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", SETTING_KEY + ".json")


def issue_lint_since(ws):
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
    return number is not None and since is not None and number < since


def legacy_config_problem(cfg):
    if isinstance(cfg, dict) and isinstance(cfg.get("gates"), dict) and "issue_lint_since" in cfg["gates"]:
        return ("設定檔的 [gates] issue_lint_since 已不再使用：門檻改由 init 寫入 <ws>/.herdr-tracks/settings/，agent 不得自行修改。"
                f"請移除該設定，並請使用者執行 python3 -I {tool_paths.init_tool('guided.py')} --ws <ws> 回答")
    return None


def kind_from_labels(labels, default="feature"):
    return "research" if "research" in (labels or ()) else default


PATH_TOKEN = re.compile(r"[\w.*-]+(?:/[\w.*-]+)*/?")
TEST_PATH = re.compile(r"(?<![a-z0-9_.-])(?:tests/|test_[\w.*-]*\.py(?![a-z0-9_.-]))")
PRODUCT_FILE = re.compile(r".+\.(?:py|md|sh|bash|toml|json|ya?ml|txt|ini|cfg|js|ts)$")
APPROVAL_FIELD = r"^[ \t]*(?:[-*][ \t]+)?使用者核准：[ \t]*"
APPROVAL = re.compile(
    APPROVAL_FIELD + r"https://github\.com/[A-Za-z0-9-]+/[\w.-]+/issues/[1-9][0-9]*"
    r"#issuecomment-[1-9][0-9]*[ \t]*\r?$", re.M
)


def _test_targets(body):
    for token in PATH_TOKEN.findall(body.lower().replace("\\", "/")):
        path = token.rstrip(".")
        while len(path) > 2 and path[0] in "*_" and path[0] == path[-1]:
            path = path[1:-1].rstrip(".")
        if TEST_PATH.search(path) or path.endswith("/tests"):
            yield True
        elif PRODUCT_FILE.fullmatch(path) or ("/" in path and re.search(r"[a-z]", path)):
            yield False


def _is_test_interface(target):
    if any(_test_targets(target)):
        return True
    args = [word.strip("`'\"*").lower() for word in target.split()]
    if args == ["tests"]:
        return True
    runner = None
    for arg in args:
        command = arg.replace("\\", "/").rsplit("/", 1)[-1]
        if command in {"unittest", "pytest", "discover"}:
            runner = command
            continue
        if runner == "discover":
            arg = re.sub(r"^(?:--start-directory=|-s)", "", arg).strip("'\"")
        if runner and re.fullmatch(r"(?:\w+\.)*(?:tests|test_\w+)(?:\.\w+)*", arg):
            return True
    return False


GRANT_PATH = ".herdr-tracks/upgrade-delegation.json"
PROOFS = ("現有行為", "未涵蓋", "測試範圍")
DELEGATION_FIELD = re.compile(
    rf"^[ \t]*(?:[-*][ \t]+)?(委託核准|委託記錄|{'|'.join(PROOFS)})：(.*)$", re.M
)


def _grant_errors(ws):
    if not ws:
        return ["請指定 --ws 以核對委託記錄"]
    root = Path(ws).resolve()
    record = root / GRANT_PATH
    if record.is_symlink() or record.parent.is_symlink():
        return ["委託記錄不可使用符號連結"]
    try:
        grant = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["委託記錄不存在、已撤回或格式錯誤"]
    if not isinstance(grant, dict) or grant.get("workspace") != str(root):
        return ["委託記錄的工作區不符"]
    approval = grant.get("test_approval")
    if not isinstance(approval, dict):
        return ["委託記錄缺少核准純測試 issue 的項目"]
    try:
        config = tomllib.loads((root / "sf.toml").read_text(encoding="utf-8"))
        repo = config["forge"]["repo"]
    except (OSError, ValueError, KeyError, TypeError):
        return ["無法從 sf.toml 核對 repo"]
    if not isinstance(repo, str) or not repo.strip() or approval.get("repo") != repo:
        return ["測試委託的 repo 不符"]
    return []


def _approval_errors(text, ws, tests_only):
    prose = "".join(line for _, _, line, code in markdown_blocks(text) if not code)
    fields = {}
    for key, value in DELEGATION_FIELD.findall(prose):
        fields.setdefault(key, []).append(value.strip())
    personal = re.search(APPROVAL_FIELD, prose, re.M)
    if "委託核准" not in fields and "委託記錄" not in fields:
        if not tests_only or APPROVAL.search(text):
            return []
        return ["內容只修改測試檔或測試目錄，請另起一行填寫「使用者核准：」並附上使用者核准留言的 GitHub 連結（含 #issuecomment-編號）"]
    errs = []
    if personal:
        errs.append("委託核准不可使用「使用者核准：」欄位")
    role = os.environ.get("HERDR_TRACKS_ROLE")
    if fields.get("委託核准") != ["coordinator"] or (
        role != "coordinator" and (role or os.environ.get("HERDR_TRACKS_AGENT"))
    ):
        errs.append("只有 coordinator 可填寫「委託核准：coordinator」")
    if fields.get("委託記錄") != [GRANT_PATH]:
        errs.append(f"請填寫「委託記錄：{GRANT_PATH}」")
    else:
        errs.extend(_grant_errors(ws))
    for key in PROOFS:
        values = fields.get(key, [])
        if len(values) != 1 or EMPTY.fullmatch(values[0]):
            errs.append(f"請為「{key}」填寫一項依據")
    return errs


def check_issue(text, kind="feature", ws=None):
    if kind not in KINDS:
        raise ValueError(f"未知的 issue 種類：{kind!r}（可用：{', '.join(KINDS)}）")
    errs = []
    for title in ISSUE_SECTIONS:
        if kind == "research" and title == "Test seams":
            continue
        body = _section(text, title)
        if body is None:
            errs.append(f"缺少「## {title}」段落")
        elif not body or re.fullmatch(r"_no response_", body, re.I):
            errs.append(f"「{title}」段落是空的")
    seam = _section(text, "Test seams")
    if seam and kind != "research":
        parsed, serrs = seams.parse_seams(text)
        errs += [f"Test seams：{e}（格式：介面：檔案路徑或指令｜抓得到：…｜抓不到：…）" for e in serrs]
        for item in parsed:
            interface = item["interface"]
            target = interface.removeprefix("介面：").strip()
            if not interface.startswith("介面：") or EMPTY.fullmatch(target):
                errs.append(f"Test seams：請將「{interface}」寫成「介面：產品檔案路徑或指令」")
            elif _is_test_interface(target):
                errs.append(f"Test seams：請將「{target}」改為產品的公開介面或內容")
    visible = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    content = re.sub(APPROVAL_FIELD + r".*$", "", _section(visible, "內容") or "", flags=re.M)
    targets = set(_test_targets(re.sub(r"https?://\S+", "", content, flags=re.I)))
    errs.extend(_approval_errors(visible, ws, tests_only=targets == {True}))
    acc = _section(text, "驗收標準")
    if acc and kind != "research" and not re.search(r"^\s*[-*]\s*\[[ xX]\]", acc, re.M):
        errs.append("驗收標準需要至少一個核取方塊（- [ ] …）")
    rel = _section(text, "相關")
    if rel and not re.search(r"上層[：:]\s*#\d+", rel):
        errs.append("相關需要寫上層 issue，例如「上層：#141」")
    return errs + _privacy(text)


def _has_evidence(body):
    if re.search(r"https?://[^\s<>`]+", body) or FILE_LINE.search(body):
        return True
    for _, _, block, code in markdown_blocks(body):
        if code and COMMAND.search(block):
            return True
    return False


def check_issue_submission(text, kind, labels, ws=None):
    errs = check_issue(text, kind_from_labels(labels, kind), ws)
    if kind == "bug" or any(label.casefold() == "bug" for label in labels):
        for title in REPAIR_SECTIONS:
            body = _section(text, title)
            if body is None:
                errs.append(f"缺少「## {title}」段落")
            elif not _has_evidence(body):
                errs.append(f"「{title}」須附指令輸出區塊（$ 指令後另行列出輸出）、檔案:行號或連結")
    return errs


def check_pr(text):
    errs = []
    ids = sorted(set(pr_gates.CLOSES_RX.findall(text)))
    if len(ids) != 1:
        errs.append(f"需要恰好一個 Closes #n（目前 {len(ids)} 個）")
    elif reason := pr_gates.single_issue.validate({"body": text}):
        errs.append(reason)
    for title in pr_gates.DESC_SECTIONS:
        if not (pr_gates._section(text, title) or "").strip():
            errs.append(f"缺少或為空的段落：## {title}")
    table = pr_gates._section(text, "Commit 對照表")
    if table and not pr_gates.SHA_TOKEN.search(table):
        errs.append("Commit 對照表需要列出 commit SHA（紅／綠／整理）")
    if pr_gates.EVIDENCE_HEAD_RX.search(text):
        errs.append("描述不重貼測試證據（## Red evidence／## Green evidence）；證據在 commit 訊息，補充用留言")
    return errs + _privacy(text)


COMMENT_KINDS = ("handoff", "review", "decision")
COMMENT_EVIDENCE = re.compile(
    r"(?<![\w+.-])https://[\w-]+(?:\.[\w-]+)*"
    r"|(?<![a-zA-Z0-9_])[0-9a-fA-F]{40}(?![a-zA-Z0-9_])"
)
FILE_EVIDENCE = re.compile(r"`([^`:\r\n]+):[1-9][0-9]*`")
FILLERS = ("大家好", "各位好", "您好", "你好", "感謝", "謝謝", "辛苦了", "希望對你有幫助",
           "希望對您有幫助", "如有任何問題", "請隨時", "總結來說", "綜上所述")


def _has_file_evidence(prose):
    cwd = Path.cwd()
    root = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), None)
    if root is None:
        return False
    for name in FILE_EVIDENCE.findall(prose):
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or not ("/" in name or path.suffix):
            continue
        try:
            target = (root / path).resolve(strict=True)
            if target.is_relative_to(root) and target.is_file():
                return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False


def check_comment(text, kind):
    errors = _privacy(text)
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not first.startswith("結論："):
        errors.append(f"{kind} 第一個非空白行須以「結論：」開頭")
    prose = re.sub(r"^[ \t]*```json[ \t]*\r?\n.*?^[ \t]*```[ \t]*\r?$", "", text, flags=re.M | re.S)
    prose = re.sub(r"^\[decision:.*?\]$", "", prose, flags=re.M).strip()
    if any(phrase in prose for phrase in FILLERS):
        errors.append("請刪除開場白、客套或重複摘要")
    if not COMMENT_EVIDENCE.search(prose) and not _has_file_evidence(prose):
        errors.append("請附 HTTPS 連結、庫內的 `檔案路徑:行號` 或 40 碼完整 SHA")
    return errors + check_evidence(text)


def _example(mode):
    name = "issue.md" if mode == "issue" else "pr.md"
    try:
        with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "(範本不存在：.agents/skills/tdd-workflow/templates/" + name + ")"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("issue", "pr", *COMMENT_KINDS))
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
    labels = [x.strip() for x in a.labels.split(",") if x.strip()]
    if a.mode in COMMENT_KINDS:
        errs = check_comment(text, a.mode)
    else:
        errs = check_issue_submission(text, a.kind, labels, a.ws) if a.mode == "issue" else check_pr(text)
    if not errs:
        return 0
    print(f"✗ {a.mode} 描述格式不符：")
    for e in errs:
        print(f"    - {e}")
    if a.mode in COMMENT_KINDS:
        return 1
    print("\n範例（.agents/skills/tdd-workflow/templates/%s）：\n" % ("issue.md" if a.mode == "issue" else "pr.md"))
    print(_example(a.mode))
    return 1


if __name__ == "__main__":
    sys.exit(main())
