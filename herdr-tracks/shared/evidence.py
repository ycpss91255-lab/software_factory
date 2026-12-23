import json
import re

import handoff


def markdown_blocks(text, errors=None):
    fence = None
    offset = 0
    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                yield opening, end, text[start:offset], True
                fence = None
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence, opening, start = marker[1], offset, end
        else:
            yield offset, end, line, False
        offset = end
    if fence and errors is not None:
        errors.append("程式碼圍欄未閉合")


FILE_LINE = re.compile(
    r"(?<![A-Za-z0-9_./-])(?:[A-Za-z0-9_./-]*/|[A-Za-z0-9_-]+\.)[A-Za-z0-9_.-]+:[1-9]\d*\b"
)


COMMENT_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
HEADING = re.compile(r"^ {0,3}#{2,3}[ \t]+(.+)")
COMMAND = re.compile(r"^[ \t]*\$[ \t]+\S[^\n]*\n\s*\S", re.M)
GUESS = re.compile("應該是|可能|推定|推測|大概|或許|看起來")
SOURCE = re.compile(r"https?://[\w.-]+")
ISSUE = re.compile(r"#[1-9]\d*")
MARKER = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
FIELD = re.compile(r"^(決定|決策|阻擋|依據|根據)\s*[:：]")


def check_item(text, label, decision=False, required=False, allow_issue=False, allow_output=True):
    errors = []
    if allow_output:
        content = []
        for _, _, block, code in markdown_blocks(text, errors):
            if code and COMMAND.match(block):
                required = False
            else:
                content.append(block)
        text = "\n".join(content)
    if decision and "未驗證" in text:
        errors.append(f"{label}不得採用未驗證內容")
    elif GUESS.search(text) and "未驗證" not in text:
        errors.append(f"{label}含推測字眼，須在同一項標明未驗證")
    if required and not FILE_LINE.search(text) and not SOURCE.search(text) and not (allow_issue and ISSUE.search(text)):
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


SECTION_NAMES = ("決定", "決策", "阻擋")


def _section_title(text):
    return "".join(char for char in re.sub(r"<[^>]+>", "", text) if char.isalpha())


def _comment_items(prose, errors, research_title=None):
    sections = []
    parts = []
    label = ""
    listed = False
    output = False
    number = 0
    for _, _, raw, code in markdown_blocks(prose, errors):
        number += 1
        section = sections[-1][1] if sections else ""
        if code:
            opening = number
            number += len(raw.splitlines()) + 1
            if research_title:
                command = COMMAND.search(raw) if research_title == "最小範例" else None
                prose_lines = raw[:command.start()] if command else raw
                for i, line in enumerate(prose_lines.splitlines(), opening + 1):
                    yield "", False, False, line, [i]
                if command:
                    output = bool(parts)
                continue
            if section and not parts:
                errors.append(f"{section}只接受清單，請先寫「- 項目」再附指令輸出")
            if COMMAND.match(raw):
                output = bool(parts)
            elif section:
                errors.append(f"{section}清單只接受指令及輸出區塊")
            else:
                for i, line in enumerate(raw.splitlines(), opening + 1):
                    yield "", False, False, line, [i]
            continue
        if not raw.strip():
            continue
        heading = COMMENT_HEADING.match(raw)
        line = raw.strip().replace("**", "").replace("__", "")
        if not section:
            line = re.sub(r"^(?:>[ \t]*)+", "", line)
        title = _section_title(raw)
        if not heading and title in SECTION_NAMES:
            errors.append("段落名稱請改用井號標題，例如「## 決定」")
            continue
        marker = MARKER.match(line)
        field = FIELD.match(line)
        if section and parts and raw[0].isspace() and field and field[1] in SECTION_NAMES:
            errors.append(f"{field[1]}須另起一項，不能寫在續行")
            continue
        continuation = not field or (listed and (bool(section) or field[1] in ("依據", "根據")))
        if (parts and not marker and not heading and continuation
                and raw[0].isspace() and not line.startswith((">", "|"))):
            parts.append(line)
            numbers.append(number)
            continue
        if parts:
            yield label, listed, output, "\n".join(parts), numbers
            parts = []
            output = False
        if heading:
            level = len(heading[1])
            while sections and sections[-1][0] >= level:
                sections.pop()
            if title in SECTION_NAMES:
                parent = sections[-1][1] if sections else ""
                sections.append((level, parent if parent in ("決定", "決策") else title))
            yield "", False, False, line, [number]
            continue
        if section and not marker:
            errors.append(f"{section}只接受清單，請使用「- 項目」並縮排續行")
            continue
        listed = bool(marker)
        if marker:
            line = line[marker.end():]
            field = FIELD.match(line)
        label = section or (field[1] if field else "")
        if field:
            if field[1] in ("決定", "決策"):
                label = field[1]
            line = line[field.end():]
        parts = [line]
        numbers = [number]
    if parts:
        yield label, listed, output, "\n".join(parts), numbers


def _check_handoff_fences(body):
    errors = []
    for start, end, raw, code in markdown_blocks(body):
        if not code or not raw.lstrip().startswith("{"):
            continue
        if handoff.JSON_BLOCK.fullmatch(body[start:end].strip()):
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict) and {"decisions", "blockers"}.intersection(data):
            errors.append("請使用交接格式，以三個反引號加 json 開始區塊")
    return errors


def check_comment(body, *, research_title=None):
    errors = _check_handoff_fences(body)
    prose = body
    end = len(body.rstrip())
    for match in handoff.JSON_BLOCK.finditer(body):
        data = handoff.parse(match.group())
        if data is None or not {"decisions", "blockers"}.intersection(data):
            continue
        errors.extend(_handoff(data))
        if match.end() == end and not handoff.validate(data):
            prose = body[:match.start()]
    formal = bool(re.search(r"(?m)^\S+ 決定（", prose))
    if formal and not re.search(r"(?m)^(?:依據|根據)[:：]", prose):
        errors.append("決策留言缺少依據")
    for name, listed, output, line, _ in _comment_items(prose, errors, research_title):
        basis = name in ("依據", "根據")
        decision = name in ("決定", "決策")
        required = basis or name == "阻擋" or (decision and (listed or not formal))
        errors.extend(check_item(line, name or "留言", decision=formal or decision,
                                 required=required and not output, allow_output=False,
                                 allow_issue=formal and basis))
    return errors
