"""init 內建項目（#250）：trust（沿用 trust.py）、issue-pr-templates（沿用 init_templates.py）。
其他項目（記憶、標籤、hook、政策檔…）由後續 issue 掛入：在自己的模組寫一個回傳 init.Item 清單的函式，
把它加進本檔的 PROVIDERS（本檔是唯一的載入點）；框架與命令列不用改。"""
import json
import os
import subprocess
import sys
import tomllib

import guided
import init
import init_contract
import init_sandbox
import init_templates
import policy
import trust
import wtlayout

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import body_lint  # noqa: E402


def _targets(ws):
    return [ws, os.path.join(ws, "src")]


def _authorized(ws, path):
    """init 角色的範圍檢查（政策檔 [trust] init）：只可信任 ws 與 ws/src。"""
    verdict, why = policy.decide_trust(policy.load(), "init", path, {"ws": ws})
    if verdict != "allow":
        raise init.InitError(why)


def _changes(ctx):
    out = []
    for path in _targets(ctx.ws):
        _authorized(ctx.ws, path)
        for k in trust.KINDS:
            if trust.state(k, ctx.home, path, strict=True) == "unknown":
                raise ValueError(f"{k} 的設定檔無法解析，不修改（請先自行修正）")
        out += trust.plan(ctx.home, path, list(trust.KINDS))
    return out


def trust_check(ctx):
    try:
        ch = _changes(ctx)
    except (ValueError, init.InitError) as e:      # 設定檔無法解析或超出 init 角色範圍：交給使用者處理，不寫
        return init.Status("conflict", f"無法判定或不可信任：{e}")
    if not ch:
        return init.Status("done", "ws 與 src 都已信任（claude、codex、agy）")
    diff = "\n".join(f"{c['file']}：{c['preview'].replace(chr(10), ' / ')}" for c in ch)    # 預覽要看得到實際寫入的設定檔與內容
    return init.Status("missing", "；".join(f"{c['kind']}：{c['path']}" for c in ch), diff)


def trust_apply(ctx):
    trust.apply(ctx.home, _changes(ctx))


TEMPLATES = os.path.abspath(init_templates.DEFAULT_TEMPLATES)
TEMPLATE_BRANCH = init_templates.DEFAULT_BRANCH_NAME


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def _template_wt(ws):
    return wtlayout.new_path(ws, TEMPLATE_BRANCH, issue="init")   # 沒有 issue：第一層用途名 init（#238）


def _diffs(files):
    return "\n".join(f["diff"].rstrip("\n") for f in files if f.get("diff"))


def templates_check(ctx):
    """模板檔狀態。src 的預設分支上缺檔、但工作分支的 worktree 已有完整檔案時算 done（待以 PR 提交），重跑才冪等。"""
    src = os.path.join(ctx.ws, "src")
    if not _is_repo(src):
        return init.Status("conflict", f"{src} 不存在或不是 git repo，模板無處可放（先完成工作區結構）")
    try:
        files = init_templates.classify(TEMPLATES, src)
        if all(f["status"] == "identical" for f in files):
            return init.Status("done", "src 已有全部模板檔")
        wt = _template_wt(ctx.ws)
        if _is_repo(wt):
            wfiles = init_templates.classify(TEMPLATES, wt)
            if any(f["status"] == "missing" for f in wfiles):
                return init.Status("conflict", f"{wt} 已存在但缺模板檔，請自行處理（init 不覆蓋、不重建）")
            if any(f["status"] == "differs" for f in wfiles):
                return init.Status("conflict", f"{wt} 中有已存在但內容不同的檔，不覆蓋；請自行決定是否合併", _diffs(wfiles))
            return init.Status("done", f"已寫入工作分支 {TEMPLATE_BRANCH}（{wt}），尚未提交；請以 PR 提交，init 不 commit、不 push")
    except (init_templates.InitError, OSError) as e:
        return init.Status("conflict", f"無法判定模板狀態：{e}")
    if any(f["status"] == "missing" for f in files):
        n = sum(f["status"] == "missing" for f in files)
        return init.Status("missing", f"src 缺 {n} 個模板檔；會在另一個 worktree 與分支 {TEMPLATE_BRANCH} 建立，不動預設分支", _diffs(files))
    return init.Status("conflict", "src 已有同名但內容不同的模板檔，不覆蓋；請自行決定是否合併", _diffs(files))


def templates_apply(ctx):
    init_templates.run(os.path.join(ctx.ws, "src"), apply=True,
                       templates=TEMPLATES, base=ctx.options.get("base"))


def core_items():
    return [
        init.Item("trust", init_contract.REQUIRED_ITEMS["trust"], trust_check,
                  "要預先信任工作區根與 src 嗎？（claude、codex、agy 第一次在資料夾啟動就不會卡在信任提示）", trust_apply),
        init.Item("issue-pr-templates", init_contract.REQUIRED_ITEMS["issue-pr-templates"], templates_check,
                  "要在 src 的工作分支建立 issue 表單與 PR 模板嗎？（不 commit、不 push，之後以 PR 提交）", templates_apply,
                  writes_repo=True),
    ]


def _query_account():
    """唯讀查詢用的 gh 帳號：只取設定檔（環境變數 HERDR_TRACKS_CONFIG，或 guided.py --config）的 [forge.accounts] admin，其次 lead；
    不依賴 gh 的 active 帳號（ghscan 規則），也不猜；沒有設定檔或帳號回 None。"""
    path = os.environ.get("HERDR_TRACKS_CONFIG")
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            acct = (tomllib.load(f).get("forge") or {}).get("accounts") or {}
    except (OSError, ValueError):
        return None
    for role in ("admin", "lead"):
        if isinstance(acct.get(role), str) and acct[role].strip():
            return acct[role].strip()
    return None


def run_gh(args, cwd):
    """唯讀 gh 查詢（可被測試替換）：回傳 (結束碼, 輸出)。只用 issue list／pr list，不改任何東西；
    以設定檔指定的帳號執行（token 只放進子行程的 GH_TOKEN），沒有帳號就不查（結束碼 1）。"""
    user = _query_account()
    if not user:
        return 1, "沒有設定檔帳號可用於唯讀查詢（請以 guided.py --config 指定設定檔）"
    try:
        tok = subprocess.run(["gh", "auth", "token", "--user", user], capture_output=True, text=True, timeout=30)
        if tok.returncode != 0 or not tok.stdout.strip():
            return 1, f"取不到帳號 {user} 的 token"
        env = dict(os.environ, GH_TOKEN=tok.stdout.strip(), GH_PROMPT_DISABLED="1")
        p = subprocess.run(["gh", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return p.returncode, p.stdout


def next_number_default(ws):
    """該 repo（<ws>/src）目前最大的 issue／PR 編號加一，字串；任何查詢失敗或輸出無法解析回 None（不猜）。
    issue 與 PR 共用同一組編號，各取最新一筆再取最大值。只是提示給使用者確認的預設值，不是答案。"""
    top = 0
    for kind in ("issue", "pr"):
        rc, out = run_gh([kind, "list", "--state", "all", "--limit", "1", "--json", "number"], os.path.join(ws, "src"))
        if rc != 0:
            return None
        try:
            rows = json.loads(out)
            nums = [r["number"] for r in rows]
            if not isinstance(rows, list) or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in nums):
                return None
        except (ValueError, KeyError, TypeError):
            return None
        top = max([top, *nums])
    return str(top + 1)


def lint_since_items():
    """既有 issue 豁免門檻（#242）：issue 編號小於它的既有 issue 不套用 Test seams 與格式檢查。
    門檻只由使用者在 TTY 確認後寫入 <ws>/.herdr-tracks/settings/issue_lint_since.json；預設值是目前最大編號加一，不是寫死的數字。"""
    q = guided.Question(
        "issue-lint-since", body_lint.SETTING_KEY,
        "既有 issue 豁免門檻：編號小於它的 issue 不套用 Test seams 與格式檢查，要設成多少？",
        "填 >= 1 的整數。建議值是這個 repo 目前最大的 issue／PR 編號加一（編號小於它的都是既有 issue，編號大於或等於它的新 issue 照常檢查）；"
        "寫入後只有重新執行 init 的引導式設定才能改，agent 不得修改",
        body_lint.validate_since, default=next_number_default)
    return [guided.question_item("issue-lint-since", init_contract.REQUIRED_ITEMS["issue-lint-since"], [q], "要設定既有 issue 豁免門檻嗎？（Test seams 與格式檢查只對編號大於或等於它的 issue 生效；答案只能由使用者在 TTY 輸入）")]


PROVIDERS = [core_items, lint_since_items, init_sandbox.sandbox_items]     # 每個元素是「無參數、回傳 init.Item 清單」的函式；後續 issue 在此追加
# 引導式題目用 guided.question_item 掛入真實項目（目前只有 issue-lint-since，#242）；示範項目不得進這裡
# （use 預檢要求所有已註冊項目 done，示範項目 guided-demo 永遠無法完成，只存在於測試與文件）


def builtin_items():
    return [it for provider in PROVIDERS for it in provider()]
