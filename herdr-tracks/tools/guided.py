#!/usr/bin/env python3
"""引導式設定（#252）：固定腳本檢查、缺少就詢問使用者、agent 不猜值。

題目註冊介面：項目以 init.Item(questions=(guided.Question(...), ...)) 宣告題目（建議用 guided.question_item 建立項目）。
  Question.id        題目 id（小寫英數、-、_；全註冊表唯一）
  Question.key       目的設定鍵（答案存成 <ws>/.herdr-tracks/settings/<key>.json；全註冊表唯一）
  Question.prompt    問題文字；Question.help 說明（每題都會顯示）
  Question.validate  驗證函式：validate(原始字串) -> 正規化後的值；格式錯誤丟 ValueError（訊息會顯示並重問）
  Question.default   預設值（可選；必須通過 validate）。只在 TTY 逐題詢問、使用者按 Enter 接受時才採用；無 TTY 與 agent 路徑一律不套用
"""
import dataclasses
import os
import re
import sys
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import init  # noqa: E402

ID_RX = re.compile(r"^[a-z][a-z0-9_-]*$")
KEY_RX = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclasses.dataclass
class Question:
    id: str
    key: str
    prompt: str
    help: str
    validate: Callable
    default: Optional[str] = None


def _text(v):
    return isinstance(v, str) and bool(v.strip())


def validate_questions(questions, existing=()):
    """註冊時驗證題目宣告；任何不合格（含與 existing 重複的 id、key）一律丟 InitError。"""
    seen_id = {q.id for q in existing}
    seen_key = {q.key for q in existing}
    for q in questions:
        if not isinstance(q.id, str) or not ID_RX.match(q.id):
            raise init.InitError(f"題目 id 需為小寫英數、-、_ 且以字母開頭：{q.id!r}")
        if not isinstance(q.key, str) or not KEY_RX.match(q.key):
            raise init.InitError(f"題目 {q.id} 的設定鍵需為小寫英數、-、_ 且以字母開頭（不可含路徑）：{q.key!r}")
        if not _text(q.prompt) or not _text(q.help):
            raise init.InitError(f"題目 {q.id} 需要問題文字（prompt）與說明（help）")
        if not callable(q.validate):
            raise init.InitError(f"題目 {q.id} 需要可呼叫的驗證函式（validate）")
        if q.id in seen_id or q.key in seen_key:
            raise init.InitError(f"題目 {q.id}（鍵 {q.key}）與已註冊的題目 id 或設定鍵重複")
        seen_id.add(q.id)
        seen_key.add(q.key)
        if q.default is not None:
            try:
                q.validate(q.default)
            except ValueError as e:
                raise init.InitError(f"題目 {q.id} 的預設值不合格：{e}") from e
            if not _text(q.default):
                raise init.InitError(f"題目 {q.id} 的預設值不可為空")


def _check(questions):
    def check(ctx):
        return init.Status("missing", "；".join(q.key for q in questions))
    return check


def _no_apply(ctx):
    raise init.InitError("引導式項目只能由使用者在 TTY 回答，init 不代寫")


def question_item(name, version, questions, question):
    """建立帶題目的 init 項目；check 看 <ws>/.herdr-tracks/settings/ 是否已有答案，apply 永遠拒絕（答案只來自使用者）。"""
    qs = tuple(questions)
    return init.Item(name, version, _check(qs), question, _no_apply, questions=qs)


def settings_path(ws, key):
    raise NotImplementedError


def status(ctx, questions):
    raise NotImplementedError


def write_answers(ctx, pairs):
    raise NotImplementedError
