"""init 內建項目（#250）：trust（沿用 trust.py）、issue-pr-templates（沿用 init_templates.py）。
其他項目（記憶、標籤、hook、政策檔…）由後續 issue 掛入：在自己的模組寫一個回傳 init.Item 清單的函式，
把它加進本檔的 PROVIDERS（本檔是唯一的載入點）；框架與命令列不用改。"""
import os
import re

import guided
import init
import init_templates
import policy
import trust


def _targets(ws):
    return [ws, os.path.join(ws, "src")]


def _authorized(ws, path):
    """init 角色的範圍檢查（政策檔 [trust] init）：只可信任 ws 與 ws/src。"""
    verdict, why = policy.decide_trust(policy.load(), "init", path, {"ws": ws, "worktree_dir": ".worktree"})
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
    return init.Status("missing", "；".join(f"{c['kind']}：{c['path']}" for c in ch))


def trust_apply(ctx):
    trust.apply(ctx.home, _changes(ctx))


TEMPLATES = os.path.abspath(init_templates.DEFAULT_TEMPLATES)
TEMPLATE_BRANCH = init_templates.DEFAULT_BRANCH_NAME


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def _template_wt(ws):
    return os.path.join(ws, ".worktree", TEMPLATE_BRANCH.replace("/", "-"))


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
    init_templates.run(os.path.join(ctx.ws, "src"), apply=True, worktree_dir=os.path.join(ctx.ws, ".worktree"),
                       templates=TEMPLATES, base=ctx.options.get("base"))


def core_items():
    return [
        init.Item("trust", 1, trust_check,
                  "要預先信任工作區根與 src 嗎？（claude、codex、agy 第一次在資料夾啟動就不會卡在信任提示）", trust_apply),
        init.Item("issue-pr-templates", 1, templates_check,
                  "要在 src 的工作分支建立 issue 表單與 PR 模板嗎？（不 commit、不 push，之後以 PR 提交）", templates_apply,
                  writes_repo=True),
    ]


def _demo_label(v):
    v = v.strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", v):
        raise ValueError("只能是小寫英數與 -，以字母開頭，最長 32 字")
    return v


def guided_items():
    """引導式設定的示範項目（#252）：展示題目註冊介面。後續項目（成本上限、git 身分、ruleset…）比照 question_item 掛入。"""
    return [guided.question_item(
        "guided-demo", 1,
        [guided.Question("demo-label", "demo_label", "替這個工作區取一個短標籤",
                         "示範題：標籤只用小寫英數與 -，之後的設定可引用它；不需要時可跳過", _demo_label, default="demo")],
        "要回答示範題嗎？（引導式設定示範；答案只能由使用者在 TTY 輸入）")]


PROVIDERS = [core_items, guided_items]     # 每個元素是「無參數、回傳 init.Item 清單」的函式；後續 issue 在此追加


def builtin_items():
    return [it for provider in PROVIDERS for it in provider()]
