import re


ARGUMENT = re.compile(
    r"(?<![A-Za-z0-9_-])(?:--[A-Za-z][\w-]*|-(?!I)[A-Za-z])`?(?:\s*=\s*|\s+)"
    r"[`\"']?((?:\.[/\\])?herdr-tracks[/\\][a-zA-Z0-9_./\\-]+)"
)


def prose_arguments(text):
    return [
        (number, match.group(1).rstrip("."))
        for number, line in enumerate(text.splitlines(), 1)
        for match in ARGUMENT.finditer(line)
    ]
