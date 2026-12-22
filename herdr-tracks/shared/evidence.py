import json
import re


GUESS = re.compile("應該是|可能|推定|推測|大概|或許|看起來")
SOURCE = re.compile(r"https?://[\w.-]+|[\w./-]+\.[\w-]+:[1-9]\d*")
ISSUE = re.compile(r"#[1-9]\d*")
OUTPUT = re.compile(r"(?ms)^[ \t]*```[^\n]*\n(.*?)^[ \t]*```[ \t]*$")
FIELD = re.compile(r"^(?:[-*+] |\d+\. )?(決定|決策|阻擋|依據|根據)\s*[:：]")


def check_item(text, label, decision=False, required=False, allow_issue=False, allow_output=True):
    errors = []
    if decision and "未驗證" in text:
        errors.append(f"{label}不得採用未驗證內容")
    elif GUESS.search(text) and "未驗證" not in text:
        errors.append(f"{label}含推測字眼，須在同一項標明未驗證")
    if required and not SOURCE.search(text) and not (allow_issue and ISSUE.search(text)):
        if not allow_output or not any(len(block.strip().splitlines()) >= 2 for block in OUTPUT.findall(text)):
            errors.append(f"{label}缺少可定位的根據")
    return errors


def check_decision(text, basis):
    return (check_item(text, "決定", decision=True)
            + check_item(basis, "依據", decision=True, required=True, allow_issue=True, allow_output=False))


def _handoff(data):
    errors = []
    for key in ("decisions", "blockers"):
        items = data.get(key)
        if isinstance(items, list):
            for i, item in enumerate(items):
                text = item.get("summary", "") if isinstance(item, dict) else item
                errors.extend(check_item(str(text), f"{key}[{i}]", decision=key == "decisions", required=True))
    return errors + check_item(str(data.get("next", "")), "next")


def check_comment(body):
    errors = []

    def extract(match):
        try:
            data = json.loads(match.group(1))
        except ValueError:
            return match.group()
        if not isinstance(data, dict) or not {"decisions", "blockers"} & data.keys():
            return match.group()
        errors.extend(_handoff(data))
        return ""

    prose = re.sub(r"(?ms)^```json\s*\n(.*?)^\s*```", extract, body)
    formal = bool(re.search(r"(?m)^\S+ 決定（", prose))
    if formal and not re.search(r"(?m)^(?:依據|根據)[:：]", prose):
        errors.append("決策留言缺少依據")
    lines = prose.splitlines()
    for i, line in enumerate(lines):
        line = line.strip().replace("**", "")
        field = FIELD.match(line)
        name = field[1] if field else ""
        basis = name in ("依據", "根據")
        decision = name in ("決定", "決策")
        if field:
            line = line[field.end():]
        if field and i + 1 < len(lines) and lines[i + 1].strip().startswith("```"):
            output = OUTPUT.match("\n".join(lines[i + 1:]))
            if output:
                line += "\n" + output.group()
        errors.extend(check_item(line, name or "留言", decision=formal or decision,
                                 required=basis or name == "阻擋" or (decision and not formal),
                                 allow_issue=formal and basis))
    return errors
