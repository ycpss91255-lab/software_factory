"""init 項目 sandbox-consent（#280）：docker 沙箱在非 rootless docker 上的使用者同意。

只有「設定檔啟用 [sandbox]」且「docker 不是 rootless」時才需要；其他情況（沒指定設定檔、沒啟用、rootless）直接算完成，不呼叫 docker。
同意是引導式題目：答案只能由使用者在 init 互動模式（TTY）親手輸入同意詞（sandbox.PHRASE），沒有預設值，Enter、y 都不算；
init.run 與 --apply --yes 不會代寫（引導式項目的 apply 永遠拒絕）；agent 環境與非 TTY 輸入先於任何讀寫就被拒絕。
記錄是 <ws>/.herdr-tracks/settings/sandbox_rootless_consent.json，內容綁定當時的 docker daemon；沙箱預檢（use 啟動前）自己讀它驗證，
不信任 init.json 的 done。設定檔取自環境變數 HERDR_TRACKS_CONFIG（init.py --config 會設定它），與其他唯讀查詢一致。
"""
import os
import sys
import tomllib

import guided
import init
import init_contract

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import dockerenv  # noqa: E402
import sandbox  # noqa: E402

NAME = "sandbox-consent"

PROMPT = (f"目前的 docker 不是 rootless：agent 容器背後是 root daemon，容器逃逸一次就等於整台機器。要繼續使用沙箱，請輸入 {sandbox.PHRASE} 表示同意"
          "（輸入其他任何內容都不算同意）")
HELP = (f"同意詞必須是 {sandbox.PHRASE}，只能由你本人在終端機輸入；記錄會綁定目前的 docker daemon（ID、名稱、資料目錄、DOCKER_HOST），"
        "換了 daemon 就要重新同意；預檢每次都會重新驗證。建議改用 rootless docker（不需要同意）。agent 不得代為輸入")


def _config():
    """環境變數 HERDR_TRACKS_CONFIG 指定的設定檔的 [sandbox]；沒指定回 None；讀不到或有誤丟 OSError／ValueError。"""
    path = os.environ.get("HERDR_TRACKS_CONFIG")
    if not path:
        return None
    with open(path, "rb") as f:
        return sandbox.load_config(tomllib.load(f))


def check(ctx):
    try:
        conf = _config()
    except (OSError, ValueError) as e:
        return init.Status("conflict", f"無法讀取沙箱設定（設定檔或 [sandbox] 有誤）：{e}")
    if conf is None:
        return init.Status("done", "沒有指定設定檔（--config），不檢查沙箱；要啟用沙箱請以 --config 指定設定檔後重跑 init")
    if not conf["enabled"]:
        return init.Status("done", "沙箱未啟用（[sandbox] enabled 不是 true），不需要同意記錄")
    try:
        info = dockerenv.info()
    except dockerenv.DockerError as e:
        return init.Status("conflict", f"無法判定 docker 是否為 rootless：{e}")
    if dockerenv.is_rootless(info):
        return init.Status("done", "docker 是 rootless，不需要同意記錄")
    state = sandbox.read_consent(ctx.ws)[0]
    why = sandbox.consent_problem(ctx.ws, info)
    if why is None:
        return init.Status("done", "docker 不是 rootless，使用者已同意（記錄與目前的 daemon 相符）")
    if state == "absent":
        return init.Status("missing", "docker 不是 rootless，需要使用者同意才能使用沙箱：" + why)
    return init.Status("conflict", why + "。init 不覆蓋既有記錄；請使用者確認後自行刪除該檔，再重新執行互動模式")


def _no_apply(ctx):
    raise init.InitError("同意只能由使用者在 TTY 輸入，init 不代寫")


def sandbox_items():
    q = guided.Question("sandbox-rootless-consent", sandbox.CONSENT_KEY, PROMPT, HELP, lambda raw: sandbox.validate_consent_answer(raw),
                       explicit_consent=True)
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check,
                      "要同意在非 rootless 的 docker 上使用沙箱嗎？（需要親手輸入同意詞；rootless 或未啟用沙箱時不需要）", _no_apply, questions=(q,), explicit_consent=True)]
