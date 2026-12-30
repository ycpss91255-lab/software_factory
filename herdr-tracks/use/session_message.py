#!/usr/bin/env python3
__doc__ = """lead 的 session message 工具（#380）：組出固定格式一行，並先把內容記錄在 issue。

用法（lead 在自己的 pane 執行；之後以 Claude Code 的 SendMessage 把印出的 message 原樣送給 to）：
  python3 -I session_message.py --config <設定檔> --issue <自己的 issue> --type <類型> --to <收件者> --text <內容>
  python3 -I session_message.py --config <設定檔> --issue <n> --type <類型> --to <收件者> --comment-url <既有留言連結>

類型：needs-coordinator、needs-decision、needs-info、ready-for-human（上報，只送 coordinator）、
      cross-issue（只送其他 issue 的 lead）。done 不送：coordinator 需要時查 forge。
收件者只能是 coordinator（設定檔 [coordinator] name）或其他 issue 的 lead（i<m>-claude-lead）。
--text：以 lead 帳號在 issue 留言記錄內容（上報類型同時套用該狀態標籤），訊息只帶留言連結；
--comment-url：內容已記錄（例如 lead_run 的決策請求），只檢查連結屬於該 issue 的留言。
本工具不傳訊（lead_run 與本工具都無法呼叫 SendMessage），stdout 第一行是結果 JSON，第二行是要原樣送出的訊息。
結束碼：0 成功；1 參數、設定或內容不合格（不留言、不輸出訊息）。
"""
import argparse
import json
import os
import re
import sys
import time
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import report  # noqa: E402
import roles  # noqa: E402

_LEAD = re.compile(r"^i(\d+)-claude-lead$")


def check_recipient(to, kind, issue, coordinator):
    if coordinator and coordinator.endswith("-coordinator"):
        code = re.escape(coordinator.removesuffix("-coordinator"))
        m = re.fullmatch(rf"{code}-i(\d+)-lead", to or "")
    else:
        m = _LEAD.match(to or "")
    if m:
        if int(m.group(1)) == issue:
            raise ValueError(f"收件者 {to} 是自己")
        if kind != report.CROSS_ISSUE:
            raise ValueError(f"{kind} 是上報，只送 coordinator；給其他 issue 的 lead 只能用 {report.CROSS_ISSUE}")
        return to
    if not coordinator:
        raise ValueError("無法確認 coordinator 的 session 名稱（設定檔 [coordinator] name）")
    if to != coordinator:
        raise ValueError(f"收件者只能是 coordinator（{coordinator}）或其他 issue 的 lead（i<m>-claude-lead），不能是 {to!r}；"
                         "builder、tester、reviewer、researcher 與使用者都不是收件者")
    if kind not in report.ESCALATION_LABELS:
        raise ValueError(f"{kind} 不可送給 coordinator，請改在 issue 留言")
    return to


def record_body(kind, to, text, date):
    return f"結論：lead 訊息（{date}）：{kind}\n\n收件者：{to}（session message 只帶本留言連結）\n\n{text.strip()}\n"


def compose(kind, issue, to, coordinator, io, text=None, comment_url=None, date=None):
    if kind not in report.MESSAGE_TYPES:
        raise ValueError(f"訊息類型不合法：{kind!r}，請改在 issue 留言（可用：{', '.join(report.MESSAGE_TYPES)}；done 不送）")
    check_recipient(to, kind, issue, coordinator)
    if (text is None) == (comment_url is None):
        raise ValueError("--text 與 --comment-url 必須擇一")
    if comment_url is not None:
        return {"to": to, "message": report.format_session_message(kind, issue, comment_url)}
    if not text.strip():
        raise ValueError("--text 不得空白")
    errs = report._scan(text)
    if errs:
        raise ValueError("內容未通過檢查：" + "；".join(sorted(set(errs))))
    import lead_io
    body = record_body(kind, to, text, date or time.strftime("%Y-%m-%d"))
    url = (lead_io.send_generated(io, issue, f"{body}\n依據：{io.issue_url(issue)}\n") or "").strip()
    msg = report.format_session_message(kind, issue, url)
    if kind in report.ESCALATION_LABELS:
        io.add_label(issue, kind)
    return {"to": to, "message": msg}


def configured_coordinator(cfg, path):
    return roles.coordinator_session(cfg, os.path.dirname(os.path.abspath(path)))


def verify_main(argv, io):
    ap = argparse.ArgumentParser(prog="session_message.py verify")
    ap.add_argument("--config", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--message", required=True)
    a = ap.parse_args(argv)
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        roles.load_roles(cfg)
        parsed = report.parse_session_message(a.message)
        if parsed is None or report.format_session_message(*parsed) != a.message:
            raise ValueError("訊息格式不合法，清單外的類型請改在 issue 留言")
        kind, issue, url = parsed
        check_recipient(a.to, kind, issue, configured_coordinator(cfg, a.config))
        acct = roles.resolve_accounts(cfg).get("lead")
        repo = (cfg.get("forge") or {}).get("repo")
        if not isinstance(acct, str) or not acct or not isinstance(repo, str) or not repo:
            raise ValueError("設定缺少 forge.repo 或 lead 帳號")
        if io is None:
            import lead_io
            io = lead_io.LeadIO(repo, acct)
        comment = next(
            (record for record in io.issue_comment_records(issue) if record.get("url") == url),
            None,
        )
        if comment is None:
            raise ValueError("forge 未列出該 issue 的對應留言")
        if str(comment.get("author") or "").casefold() != acct.casefold():
            raise ValueError("forge 留言作者不是該 issue 的 lead")
        if kind in report.ESCALATION_LABELS and kind not in io.labels(issue):
            raise ValueError("上報類型與 issue 狀態標籤不符")
    except (OSError, ValueError, RuntimeError) as e:
        print(json.dumps({"error": str(e)[:300]}, ensure_ascii=False))
        return 1
    print(json.dumps({"type": kind, "issue": issue, "comment_url": url}, ensure_ascii=False))
    return 0


def main(argv=None, io=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["verify"]:
        return verify_main(argv[1:], io)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--issue", type=int, required=True, help="自己的 issue（內容記錄在這裡）")
    ap.add_argument("--type", dest="kind", required=True, metavar="{" + ",".join(report.MESSAGE_TYPES) + "}")
    ap.add_argument("--to", required=True, help="coordinator 的 session 名稱，或其他 issue 的 lead（i<m>-claude-lead）")
    one = ap.add_mutually_exclusive_group(required=True)
    one.add_argument("--text", help="訊息內容（記錄在 issue，不放進 session message）")
    one.add_argument("--comment-url", help="已記錄內容的 issue 留言連結")
    a = ap.parse_args(argv)
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        roles.load_roles(cfg)
        coordinator = configured_coordinator(cfg, a.config)
        if io is None and a.text is not None:
            import lead_io
            acct = roles.resolve_accounts(cfg).get("lead")
            repo = (cfg.get("forge") or {}).get("repo")
            if not acct or not repo:
                raise ValueError("設定缺少 forge.repo 或 lead 帳號")
            io = lead_io.LeadIO(repo, acct)
            io.privacy_config = a.config
        out = compose(a.kind, a.issue, a.to, coordinator, io, text=a.text, comment_url=a.comment_url)
    except (OSError, ValueError, RuntimeError, tomllib.TOMLDecodeError) as e:
        print(json.dumps({"error": str(e)[:300]}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False))
    print(out["message"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
