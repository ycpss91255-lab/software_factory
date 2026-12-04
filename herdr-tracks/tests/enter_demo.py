"""Enter 預設的示範項目（#290）：只存在於測試。plain 是一般 y／n／s 項目，hard 是高風險（explicit_consent）的 y／n／s 項目，
risky 是引導式的同意詞題目（explicit_consent，沒有預設值）。"""
import os

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import guided  # noqa: E402
import init  # noqa: E402

PHRASE = "i-agree"


def _file_item(name, explicit):
    fname = name.replace("-", "_") + ".txt"

    def check(ctx):
        return init.Status("done" if os.path.exists(os.path.join(ctx.ws, ".herdr-tracks", fname)) else "missing", fname)

    def apply(ctx):
        ctx.write_text(os.path.join(ctx.ws, ".herdr-tracks", fname), name)

    kw = {"explicit_consent": True} if explicit else {}
    return init.Item(name, 1, check, f"要建立 {fname} 嗎？", apply, **kw)


def risky_validate(v):
    if v.strip() != PHRASE:
        raise ValueError(f"必須輸入 {PHRASE}")
    return PHRASE


def demo_provider():
    q = guided.Question("risky-consent", "risky_consent", "請輸入同意詞", f"同意詞是 {PHRASE}", risky_validate, explicit_consent=True)
    return [_file_item("enter-plain", False), _file_item("enter-hard", True),
            guided.question_item("enter-risky", 1, [q], "要同意高風險操作嗎？")]
