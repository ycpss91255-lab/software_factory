#!/usr/bin/env python3
"""引導式設定（#252）：固定腳本檢查、缺少就詢問使用者、agent 不猜值。（骨架：行為由後續 commit 補上）"""
import dataclasses
from typing import Callable, Optional


@dataclasses.dataclass
class Question:
    id: str
    key: str
    prompt: str
    help: str
    validate: Callable
    default: Optional[str] = None


def validate_questions(questions):
    raise NotImplementedError


def question_item(name, version, questions, question):
    raise NotImplementedError
