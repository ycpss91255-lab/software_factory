import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import usage


class ChatUsageTest(unittest.TestCase):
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
