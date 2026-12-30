import re

RULE = "每個 issue 各開一個 PR，僅由該 issue 的 lead 流程合併。"
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+"
                   r"(?:https://github.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d+)", re.I)
MERGE = re.compile(r"^Merge (?:remote-tracking )?branch(?:es)? (.+?)(?: into |$)|^Merge pull request #\d+ from (\S+)")


def validate(pr, issue=None, repo=""):
    def ids(text):
        found = set()
        for url, name, number in CLOSE.findall(text):
            target = (url or name).lower()
            found.add(("" if target == repo.lower() else target, int(number)))
        return found

    body = pr.get("body") or ""
    expected = ids(body)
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
    for commit in pr.get("commits", []):
        title = commit.get("subject", commit.get("messageHeadline", ""))
        message = commit.get("body", commit.get("messageBody", ""))
        if ids(title + "\n" + message) - expected:
            return RULE
        merge = MERGE.match(title)
        if merge and not integration:
            branches = re.findall(r"/(\d+)-", merge[1] or merge[2] or "")
            if any(int(other) != number for other in branches):
                return RULE
    return ""
