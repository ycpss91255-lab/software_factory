import os
import re
import shlex

GUARD_EVENT = "PreToolUse"
ERRORS = (ValueError, KeyError, TypeError, AttributeError)
SCRIPT = re.compile(r"(/\.herdr-tracks/app/hooks/[^/\s']+\.py).*", re.S)


def matcher(group):
    return group.get("matcher") or "*"


def name(event, group, hook):
    return f"{event} {matcher(group)} {hook.get('command')}"


def rows(events):
    return [(event, group, hook) for event, groups in events.items()
            for group in groups for hook in group["hooks"]]


def names(events):
    return {name(*row) for row in rows(events)}


def is_guard(item):
    return item.startswith(GUARD_EVENT + " ")


def disabled(record, standard):
    listed = record.get("disabled") if isinstance(record, dict) else None
    if not isinstance(listed, list):
        return set()
    wanted = {SCRIPT.sub(r"\1", item) for item in listed if isinstance(item, str)}
    return {item for item in standard if not is_guard(item) and SCRIPT.sub(r"\1", item) in wanted}


def _runs_from(directory, hook):
    try:
        words = shlex.split(hook.get("command") or "")
    except ValueError:
        return False
    return any(os.path.isabs(word) and os.path.realpath(os.path.dirname(word)) == directory for word in words)


def installed(events, directory):
    directory = os.path.realpath(directory)
    return {name(*row) for row in rows(events) if _runs_from(directory, row[2])}


def merge(events, standard, known, off):
    keep = {name(*row): row for row in rows(standard) if name(*row) not in off}
    managed = known | off
    homes, emptied, present = {}, [], set()
    for event, groups in events.items():
        for group in groups:
            hooks = []
            for hook in group["hooks"]:
                item = name(event, group, hook)
                if item in keep:
                    hooks.append(keep[item][2])
                    present.add(item)
                elif item not in managed:
                    hooks.append(hook)
                    continue
                homes.setdefault((event, matcher(group)), group)
            if group["hooks"] and not hooks:
                emptied.append(group)
            group["hooks"] = hooks
    for item, (event, group, hook) in keep.items():
        if item in present:
            continue
        place = (event, matcher(group))
        if place not in homes:
            homes[place] = dict(group, hooks=[])
            events.setdefault(event, []).append(homes[place])
        homes[place]["hooks"].append(hook)
    for event, groups in list(events.items()):
        left = [group for group in groups if group["hooks"] or not any(group is gone for gone in emptied)]
        if left:
            events[event] = left
        elif groups:
            del events[event]
