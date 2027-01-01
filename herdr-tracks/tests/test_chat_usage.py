import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import usage


class ChatUsageTest(unittest.TestCase):
    def chat_share(self, kind, entries):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory).resolve()
            prompt = f"{ws}/.box/sf-i1255-builder.task.md"
            if kind == "claude":
                base = dict(sessionId="s", cwd=str(ws))
                rows = [dict(base, type="user", message=dict(role="user", content=prompt))]
                rows.extend(dict(base, type="assistant", message=message) for message in entries)
            else:
                rows = [dict(type="session_meta", payload=dict(id="s", cwd=str(ws))),
                        dict(type="response_item", payload=dict(type="message", role="user", content=[
                            dict(type="input_text", text=prompt)])), *entries]
            root = ws / ("projects" if kind == "claude" else "sessions")
            root.mkdir()
            (root / "s.jsonl").write_text("".join(
                json.dumps(dict(row, timestamp="2026-12-22T01:00:00Z")) + "\n" for row in rows), encoding="utf-8")
            empty = str(ws / "absent")
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(ws) if kind == "claude" else empty,
                            CODEX_HOME=str(ws) if kind == "codex" else empty):
                data = usage.report(ws, 1255)
            self.assertEqual((data["total"]["calls"], data["total"]["output"]), (1, 100))
            lines = usage.table(data).splitlines()
            cols = [i for i, label in enumerate(lines[1].split("|")) if "對話" in label and
                    any(word in label for word in ("比", "%", "率"))]
            self.assertEqual(len(cols), 1)
            row = next(line.split("|") for line in lines[3:] if line.startswith("|builder|"))
            return float(row[cols[0]].rstrip("%"))

    def test_hidden_thinking_tokens_are_not_chat(self):
        text = "測試已通過，共十項。"
        claude = [dict(role="assistant", id="m", content=[
            dict(type="thinking", thinking="", signature="sig"), dict(type="text", text=text)],
            usage=dict(input_tokens=10, output_tokens=100, output_tokens_details=dict(thinking_tokens=80)))]
        codex = [dict(type="response_item", payload=dict(type="reasoning", summary=[], encrypted_content="sig")),
                 dict(type="response_item", payload=dict(type="message", role="assistant", content=[
                     dict(type="output_text", text=text)])),
                 dict(type="event_msg", payload=dict(type="token_count", info=dict(total_token_usage=dict(
                     input_tokens=10, output_tokens=100, reasoning_output_tokens=80))))]
        for kind, entries in (("claude", claude), ("codex", codex)):
            with self.subTest(kind=kind):
                share = self.chat_share(kind, entries)
                self.assertGreater(share, 0)
                self.assertLessEqual(share, 20)

    def test_split_or_repeated_records_keep_the_same_chat_share(self):
        text = "測試已通過，共十項。"
        blocks = [dict(type="thinking", thinking="", signature="sig"), dict(type="text", text=text),
                  dict(type="tool_use", name="read", id="t", input={"path": "file"})]
        message = dict(role="assistant", id="m", usage=dict(
            input_tokens=10, output_tokens=100, output_tokens_details=dict(thinking_tokens=80)))
        whole = [dict(message, content=blocks)]
        split = [dict(message, content=[block]) for block in (*blocks, blocks[1])]
        reply = dict(type="response_item", payload=dict(type="message", role="assistant", id="r", content=[
            dict(type="output_text", text=text)]))
        echo = dict(type="event_msg", payload=dict(type="item_completed", item=dict(
            type="AgentMessage", id="r", content=[dict(type="Text", text=text)])))
        rest = [dict(type="response_item", payload=dict(type="function_call", name="read",
                                                        arguments='{"path":"file"}')),
                dict(type="event_msg", payload=dict(type="token_count", info=dict(total_token_usage=dict(
                    input_tokens=10, output_tokens=100, reasoning_output_tokens=80))))]
        for kind, single, multiple in (("claude", whole, split),
                                       ("codex", [reply, *rest], [echo, reply, *rest])):
            with self.subTest(kind=kind):
                expected = self.chat_share(kind, single)
                self.assertGreater(expected, 0)
                self.assertEqual(self.chat_share(kind, multiple), expected)

    def test_multiple_calls_list_chat_and_other_output(self):
        for kind in ("claude", "codex"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                ws = Path(directory).resolve()
                prompt = f"{ws}/.box/sf-i1255-builder.task.md"
                base = dict(sessionId="s", cwd=str(ws))
                if kind == "claude":
                    rows = [dict(base, type="user", message=dict(role="user", content=prompt))]
                else:
                    rows = [dict(type="session_meta", payload=dict(id="s", cwd=str(ws))),
                            dict(type="response_item", payload=dict(type="message", role="user", content=[
                                dict(type="input_text", text=prompt)]))]
                for turn, text in enumerate(("第一段回覆", "第二段回覆"), 1):
                    if kind == "claude":
                        rows.append(dict(base, type="assistant", message=dict(
                            role="assistant", id=f"m{turn}", content=[dict(type="text", text=text)],
                            usage=dict(input_tokens=10, output_tokens=100,
                                       output_tokens_details=dict(thinking_tokens=80)))))
                    else:
                        rows.append(dict(type="response_item", payload=dict(
                            type="message", role="assistant", content=[dict(type="output_text", text=text)])))
                        rows.append(dict(type="event_msg", payload=dict(type="token_count", info=dict(
                            total_token_usage=dict(input_tokens=10 * turn, output_tokens=100 * turn,
                                                   reasoning_output_tokens=80 * turn)))))
                root = ws / ("projects" if kind == "claude" else "sessions")
                root.mkdir()
                (root / "s.jsonl").write_text("".join(
                    json.dumps(dict(row, timestamp="2026-12-22T01:00:00Z")) + "\n" for row in rows), encoding="utf-8")
                empty = str(ws / "absent")
                with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(ws) if kind == "claude" else empty,
                                CODEX_HOME=str(ws) if kind == "codex" else empty):
                    role = usage.report(ws, 1255)["roles"]["builder"]
                self.assertEqual((role["calls"], role["output"]), (2, 200))
                self.assertEqual((role["chat_output"], role["other_output"]), (40, 160))
                self.assertAlmostEqual(role["chat_share"], 20)

    def test_chat_share_by_role_excludes_tools_and_thinking(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory).resolve()
            stamp = "2026-12-22T01:00:00Z"
            for kind, folder in (("claude", "projects"), ("codex", "sessions")):
                root = ws / folder
                root.mkdir()
                for role, text in (("builder", "DONE"), ("tester", ""), ("lead", "DONE")):
                    sid = f"{kind}-{role}"
                    counts = dict(input_tokens=10, output_tokens=5 if role == "lead" else 20)
                    prompt = f"{ws}/.box/sf-i1255-{role}.task.md"
                    blocks = [dict(type="text", text=text)] if text else []
                    items = [dict(type="message", role="user", content=[
                        dict(type="input_text", text=prompt)])]
                    if text:
                        items.append(dict(type="message", role="assistant", content=[
                            dict(type="output_text", text=text)]))
                    if role != "lead":
                        blocks.extend([dict(type="thinking", thinking="private"),
                                       dict(type="tool_use", name="read", id="t", input={"path": "file"})])
                        items.extend([dict(type="reasoning", summary=[
                            dict(type="summary_text", text="private")]),
                                      dict(type="function_call", name="read", arguments='{"path":"file"}')])
                    if kind == "claude":
                        base = dict(sessionId=sid, cwd=str(ws))
                        rows = [dict(base, type="user", message=dict(role="user", content=prompt)),
                                dict(base, type="assistant", message=dict(
                                    role="assistant", id=sid, content=blocks, usage=counts))]
                    else:
                        rows = [dict(type="session_meta", payload=dict(id=sid, cwd=str(ws)))]
                        rows.extend(dict(type="response_item", payload=item) for item in items)
                        rows.append(dict(type="event_msg", payload=dict(
                            type="token_count", info=dict(total_token_usage=counts))))
                    (root / f"{sid}.jsonl").write_text(
                        "".join(json.dumps(dict(row, timestamp=stamp)) + "\n" for row in rows),
                        encoding="utf-8")
                empty = str(ws / "absent")
                with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(ws) if kind == "claude" else empty,
                                CODEX_HOME=str(ws) if kind == "codex" else empty), self.subTest(kind=kind):
                    data = usage.report(ws, 1255)
                    self.assertEqual(data["total"]["output"], 45)
                    table = usage.table(data)
                    self.assertNotIn("private", table)
                    header = table.splitlines()[1].split("|")
                    cols = [i for i, label in enumerate(header) if "對話" in label and
                            any(word in label for word in ("比", "%", "率"))]
                    self.assertEqual(len(cols), 1)
                    shares = {cells[1]: float(cells[cols[0]].rstrip("%"))
                              for cells in (line.split("|") for line in table.splitlines()[3:])
                              if cells[1] in data["roles"]}
                    self.assertEqual(shares["tester"], 0)
                    self.assertGreater(shares["builder"], 0)
                    self.assertLess(shares["builder"], shares["lead"])
