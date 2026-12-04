"""init 內建項目（#250）：trust（沿用 trust.py）。issue／PR 模板項目見下方。
其他項目（記憶、標籤、hook、政策檔…）由後續 issue 各自呼叫 init.register(init.Item(...)) 掛入，不改本框架。"""
import os

import init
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


def builtin_items():
    return [init.Item("trust", 1, trust_check,
                      "要預先信任工作區根與 src 嗎？（claude、codex、agy 第一次在資料夾啟動就不會卡在信任提示）", trust_apply)]
