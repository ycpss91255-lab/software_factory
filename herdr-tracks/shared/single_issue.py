import re

RULE = "每個 issue 各開一個 PR，僅由該 issue 的 lead 流程合併。"
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+"
                   r"(?:https://github.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d+)", re.I)
MERGE = re.compile(r"^Merge (?:remote-tracking )?branch(?:es)? (.+?)(?: into |$)|^Merge pull request #\d+ from (\S+)")


def references(text, repo=""):
    for match in CLOSE.finditer(text):
        target = (match[1] or match[2] or "").lower()
        start = text.rfind("\n", 0, match.start()) + 1
        end = text.find("\n", match.end())
        span = text[start:end if end >= 0 else len(text)]
        line = " ".join(part.strip() for part in span.splitlines() if part.strip())
        yield ("" if target == repo.lower() else target, int(match[3])), line


def foreign_lines(text, allowed, repo=""):
    return list(dict.fromkeys(line for key, line in references(text, repo) if key not in allowed))


def validate(pr, issue=None, repo=""):
    body = pr.get("body") or ""
    expected = {key for key, _ in references(body, repo)}
    if len(expected) != 1 or re.search(r"single-issue-exempt\s*:", body, re.I):
        return RULE
    target, number = next(iter(expected))
    if target or not number or (issue and str(number) != str(issue)):
        return RULE
    if "closingIssuesReferences" in pr:
        refs = pr["closingIssuesReferences"]
        default = (pr.get("defaultBranchRef") or {}).get("name")
        base = pr.get("baseRefName")
        if refs == []:
            if not default or not base or base == default:
                return RULE
        elif not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict) or refs[0].get("number") != number:
            return RULE
    head = pr.get("headRefName") or ""
    integration = pr.get("baseRefName") == "main" and (head == "agent" or head.startswith("milestone/"))
    refused = []
    for commit in pr.get("commits", []):
        title = commit.get("subject", commit.get("messageHeadline", ""))
        message = commit.get("body", commit.get("messageBody", ""))
        lines = foreign_lines(title + "\n" + message, expected, repo)
        merge = MERGE.match(title)
        if merge and not integration:
            branches = re.findall(r"/(\d+)-", merge[1] or merge[2] or "")
            if any(int(other) != number for other in branches) and title not in lines:
                lines.append(title)
        label = (commit.get("sha") or commit.get("oid") or "")[:7] or "未提交的訊息"
        refused += [f"{label} {line}" for line in lines]
    return f"{RULE}違規提交：{'；'.join(refused)}" if refused else ""
