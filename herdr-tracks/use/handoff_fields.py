import json
import re
import subprocess
from pathlib import Path

import body_lint
import commit_lint
import evidence
import handoff
import herdr_drive
import lead_io

REQUIRED = ("conclusion", "notes")
LIMITS = {"conclusion": 500, "notes": 4000, "findings": 20000, "fixes": 20000, "checks": 8000, "blockers": 4000}
REJECTED = "結果欄位不合格："
NEXT = {"test_writer": "builder 依紅燈提交實作", "coding": "reviewer 與驗收 tester 審查"}
IDENTITY = re.compile(r"本輪識別 ([a-z]+-r\d+)")
SECTION = "【交接 JSON 區塊"
AGENT_NAME = re.compile(handoff._AGENT_NAME.pattern, re.I | re.ASCII)
TOKEN = re.compile(r"(?<![A-Za-z0-9])" + herdr_drive._SECRET.pattern)
SUBSCRIPT = re.compile(r"(?<=[A-Za-z0-9_)\]])\[(?:-?\d+|\"[^\"\[\]]*\")\]")


def with_fields(schema):
    added = {
        "conclusion": {"type": "string", "maxLength": LIMITS["conclusion"],
                       "description": "一句結論與下一步，不寫「結論：」"},
        "notes": {"type": "array", "minItems": 1, "items": {"type": "string"},
                  "description": f"需要說明的事項，每項附根據，合計最多 {LIMITS['notes']} 字"},
    }
    return dict(schema, properties={**schema.get("properties", {}), **added},
                required=[*schema.get("required", []), *REQUIRED])


def guide():
    return (f"- conclusion：一句結論與下一步，不寫「結論：」，最多 {LIMITS['conclusion']} 字。\n"
            f"- notes：需要說明的事項，至少一項，合計最多 {LIMITS['notes']} 字。"
            "每項附 HTTPS 連結、庫內的 `檔案路徑:行號` 或 40 碼 SHA。\n"
            "- 問題清單：沿用結果檔既有的 findings、checks、fixes 或 blockers，程式會寫入留言，不在其他欄位重複。\n"
            "- 以上欄位不得含模型或工具名稱、個資、程式碼圍欄或 JSON，推測須標「未驗證」。"
            "不合格時只退回該欄位修正，不計入審查失敗次數。")


def provided(result):
    return any(key in result for key in REQUIRED)


def _flat(text):
    return " ".join(str(text).split())


def _title(text):
    return _flat(text).removeprefix("結論：").strip()


def _has_json(text):
    decoder = json.JSONDecoder()
    text = SUBSCRIPT.sub("", text)
    for match in re.finditer(r"[{\[]", text):
        try:
            decoder.raw_decode(text, match.start())
        except (ValueError, RecursionError):
            continue
        return True
    return False


def _has_evidence(text, root):
    if body_lint.COMMENT_EVIDENCE.search(text):
        return True
    for match in evidence.FILE_LINE.finditer(text):
        path = Path(match.group().rpartition(":")[0])
        if not path.is_absolute() and ".." not in path.parts and (Path(root) / path).is_file():
            return True
    return False


def _row_errors(text, source, prose):
    errors = []
    if "```" in text or "~~~" in text:
        errors.append("含程式碼圍欄")
    if _has_json(text):
        errors.append("含 JSON")
    if TOKEN.search(text):
        errors.append("含 token，請移除")
    words = evidence.FILE_LINE.sub("", re.sub(r"https?://\S+", "", prose))
    if AGENT_NAME.search(words):
        errors.append("含模型或工具名稱，請只寫角色")
    return errors or lead_io.item_errors(_flat(text), "", source)


def _rows(result):
    for item in result.get("findings") or []:
        yield "findings", f"{item['severity']}｜{item['file']}｜{item['issue']}｜修正：{item['fix']}", item["issue"] + " " + item["fix"]
    reasons = result.get("return_reasons") or []
    for index, item in enumerate(result.get("fixes") or []):
        issue = item["issue"] if isinstance(item, dict) else item
        reason = reasons[index] if index < len(reasons) else "defect"
        yield "fixes", f"{reason}｜{issue}", issue
    for item in result.get("checks") or []:
        if not item["pass"]:
            yield "checks", f"{item.get('severity') or 'major'}｜{item['id']} 未通過｜{item['reason']}", item["reason"]


def _check(result, source, root):
    errors = {}

    def reject(field, *reasons):
        errors.setdefault(field, []).extend(reasons)

    conclusion = result.get("conclusion")
    rows = []
    if not isinstance(conclusion, str) or not _title(conclusion):
        reject("conclusion", "缺少內容")
    else:
        rows.append(("conclusion", conclusion, conclusion))
    notes = result.get("notes")
    if not isinstance(notes, list) or not notes or not all(isinstance(note, str) and note.strip() for note in notes):
        reject("notes", "至少一項，每項都要有內容")
    else:
        rows += [("notes", note, note) for note in notes]
    rows += _rows(result)
    rows += [("blockers", item, item) for item in result.get("blockers") or []]
    sizes = {}
    for field, text, _ in rows:
        sizes[field] = sizes.get(field, 0) + len(text)
    for field, size in sizes.items():
        if size > LIMITS[field]:
            reject(field, f"合計 {size} 字，超過上限 {LIMITS[field]} 字")
    for field, text, prose in rows:
        if sizes[field] > LIMITS[field]:
            continue
        reasons = _row_errors(text, source, prose)
        if field == "notes" and not _has_evidence(text, root):
            reasons.append("每項須附 HTTPS 連結、庫內的檔案路徑:行號或 40 碼 SHA")
        if field == "blockers" and result.get("status") != "red_conflict":
            reasons += evidence.check_item(_flat(text), "", required=True)
        if reasons:
            reject(field, *reasons)
    return {field: list(dict.fromkeys(reasons)) for field, reasons in errors.items()}


def commit_lines(worktree, base):
    if not base or not (Path(worktree) / ".git").exists():
        return []
    try:
        log = subprocess.check_output(
            ["git", "log", "--reverse", "-z", "--format=%H%x00%B", f"origin/{base}..HEAD"],
            cwd=worktree, text=True, stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return []
    fields = log.rstrip("\0").split("\0")
    reds, lines, paired = [], [], set()
    for sha, message in zip(fields[::2], fields[1::2]):
        kind = commit_lint.kind(message)
        if kind == "red":
            reds.append(sha)
        elif kind == "green":
            refs = [red for red in reds if any(red.startswith(ref) for ref in commit_lint.RED_REF.findall(message))]
            paired.update(refs)
            lines.append(f"提交對照：紅 {'、'.join(red[:12] for red in refs) or '無'}，綠 {sha[:12]}")
    waiting = [red[:12] for red in reds if red not in paired]
    if waiting:
        lines.append(f"提交對照：尚無綠燈的紅 {'、'.join(waiting)}")
    return lines


def result_lines(result, packet):
    checks = list(packet.get("checks") or [])
    if packet.get("suite"):
        checks.append(dict(packet["suite"], kind="suite"))
    lines = []
    found = result.get("evidence")
    if isinstance(found, dict):
        lines.append(f"測試結果：本機測試{'已' if found.get('local_tests') else '未'}執行，"
                     f"紅綠 {found.get('pairs', 0)} 組")
    for kind, label in (("replay", "紅綠重播"), ("related", "相關測試"), ("suite", "完整測試")):
        codes = [check["exit_code"] for check in checks if check.get("kind") == kind and "exit_code" in check]
        if codes:
            failed = sum(code != 0 for code in codes)
            lines.append(f"測試結果：{label} {len(codes)} 項，結束碼非 0 共 {failed} 項")
    return lines


def build(result, task, role, pr, head, source, root, facts=()):
    section = task.rpartition(SECTION)[2]
    block = handoff.parse(section)
    if block is None:
        return None, ["任務缺少交接骨架，無法產生留言"]
    errors = _check(result, source, root)
    if errors:
        return None, [f"{field}（{'；'.join(reasons)}）" for field, reasons in errors.items()]
    found = IDENTITY.search(section)
    identity = found[1] if found else ""
    done = result.get("status", "done") == "done"
    blockers = [_flat(item) for item in result.get("blockers") or []]
    if result.get("status") == "red_conflict":
        blockers = [f"紅燈測試檔合併衝突：{item}（{source}）" for item in blockers]
    block.update(pr=pr, head_sha=head or "", status="ok" if done else "blocked", decisions=[], blockers=blockers,
                 next=NEXT.get(role, "lead 彙整審查結果") if done else "lead 處理阻擋項目")
    parts = ["結論：" + " ".join(x for x in (identity, _title(result["conclusion"])) if x),
             "\n".join(f"- {_flat(note)}" for note in result["notes"])]
    rows = [f"- {_flat(text)}" for _, text, _ in _rows(result)]
    if rows:
        parts.append("## 問題清單\n\n" + "\n".join(rows))
    record = [f"角色 {block['role']}，{f'PR #{pr}，' if pr else ''}head {head or '未取得'}，任務 {source}"]
    if result.get("verdict"):
        record.append(f"判定：{result['verdict']}")
    parts.append("## 程式紀錄\n\n" + "\n".join(f"- {line}" for line in [*record, *facts]))
    return handoff.render("\n\n".join(parts), block), []
