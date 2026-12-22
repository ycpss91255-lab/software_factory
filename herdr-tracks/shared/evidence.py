import re

import handoff


def markdown_blocks(text):
    fence = None
    offset = 0
    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                yield start, end, text[start:offset], True
                fence = None
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence, start = marker[1], end
        else:
            yield offset, end, line, False
        offset = end


FILE_LINE = re.compile(
    r"(?<![A-Za-z0-9_./-])(?:[A-Za-z0-9_./-]*/|[A-Za-z0-9_-]+\.)[A-Za-z0-9_.-]+:[1-9]\d*\b"
)


HEADING = re.compile(r"^ {0,3}#{2,3}[ \t]+(.+)")
COMMAND = re.compile(r"^[ \t]*\$[ \t]+\S[^\n]*\n\s*\S", re.M)
GUESS = re.compile("應該是|可能|推定|推測|大概|或許|看起來")
SOURCE = re.compile(r"https?://[\w.-]+")
ISSUE = re.compile(r"#[1-9]\d*")
MARKER = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
FIELD = re.compile(r"^(決定|決策|阻擋|依據|根據)\s*[:：]")


def check_item(text, label, decision=False, required=False, allow_issue=False, allow_output=True):
    errors = []
    if decision and "未驗證" in text:
        errors.append(f"{label}不得採用未驗證內容")
    elif GUESS.search(text) and "未驗證" not in text:
        errors.append(f"{label}含推測字眼，須在同一項標明未驗證")
    if required and not FILE_LINE.search(text) and not SOURCE.search(text) and not (allow_issue and ISSUE.search(text)):
        if not allow_output or not any(code and COMMAND.search(block) for _, _, block, code in markdown_blocks(text)):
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
        data = handoff.parse(match.group())
        if not isinstance(data, dict) or not {"decisions", "blockers"} & data.keys():
            return match.group()
        errors.extend(_handoff(data))
        return ""

    prose = handoff.JSON_BLOCK.sub(extract, body)
    formal = bool(re.search(r"(?m)^\S+ 決定（", prose))
    if formal and not re.search(r"(?m)^(?:依據|根據)[:：]", prose):
        errors.append("決策留言缺少依據")
    section = ""
    blocks = list(markdown_blocks(prose))
    for i, (_, end, line, code) in enumerate(blocks):
        if code:
            for output_line in line.splitlines():
                errors.extend(check_item(output_line, "留言", decision=formal))
            continue
        heading = HEADING.match(line)
        if heading:
            section = heading[1].strip().replace("**", "")
        line = line.strip().replace("**", "")
        marker = MARKER.match(line)
        if marker:
            line = line[marker.end():]
        field = FIELD.match(line)
        name = field[1] if field else ""
        if marker and section in ("決定", "決策", "阻擋"):
            name = section
        basis = name in ("依據", "根據")
        decision = name in ("決定", "決策") or bool(field and field[1] in ("決定", "決策"))
        if field:
            line = line[field.end():]
        if name and i + 1 < len(blocks) and blocks[i + 1][3]:
            line += "\n" + prose[end:blocks[i + 1][1]]
        errors.extend(check_item(line, name or "留言", decision=formal or decision,
                                 required=basis or name == "阻擋" or (decision and (marker or not formal)),
                                 allow_issue=formal and basis))
    return errors
