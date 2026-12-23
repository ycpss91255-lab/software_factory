import json
import re
import shlex
import sys


WATCH = "python3 -I .herdr-tracks/app/use/coordinator.py watch --all --stuck"


OPERATORS = re.compile(r"&&|\|\||\|&|&>>?|[<>]&|<<<|<<-?|>>|[;<>&|()\n]")
SEPARATORS = {";", "\n", "&", "&&", "||", "|", "|&"}
ANSI_STRING = re.compile(r"'((?:[^'\\]|\\.)*)'", re.S)
ANSI_ESCAPE = re.compile(r"""\\(?:[abfnrtv\\'"]|[0-7]{1,3}|x[\da-fA-F]{1,2}|u[\da-fA-F]{4}|U[\da-fA-F]{8})""")


def next_is_command(head, token):
    raw = token[0]
    return (raw in SEPARATORS or (raw == "(" and token[2] == [[]])
            or (head and raw in ("!", "{", "if", "while", "until", "then", "else", "elif", "do")))


class Shell:
    def __init__(self, text):
        self.text = text
        self.pos = 0

    def word(self):
        start = self.pos
        quote = ""
        nested = []
        value = []
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if not quote and (ch.isspace() or OPERATORS.match(self.text, self.pos)):
                break
            self.pos += 1
            if ch == quote:
                quote = ""
            elif not quote and ch == "$" and self.text.startswith("'", self.pos):
                literal = ANSI_STRING.match(self.text, self.pos)
                if not literal:
                    raise ValueError(self.text[start:])
                value.append(ANSI_ESCAPE.sub(lambda m: m[0].encode().decode("unicode_escape"), literal[1]))
                self.pos = literal.end()
            elif not quote and ch in "'\"":
                quote = ch
            elif ch == "\\" and quote != "'":
                if self.pos == len(self.text):
                    raise ValueError(self.text[start:])
                if self.text[self.pos] != "\n":
                    value.append(self.text[self.pos])
                self.pos += 1
            elif quote != "'" and (ch == "`" or (ch == "$" and self.text.startswith("(", self.pos))):
                if ch == "$":
                    self.pos += 1
                    nested.append(self.tokens(")"))
                else:
                    end = self.text.find(ch, self.pos)
                    if end < 0:
                        raise ValueError(self.text[start:])
                    nested.append(Shell(self.text[self.pos:end]).tokens())
                    self.pos = end + 1
                value.append("$()")
            else:
                value.append(ch)
        if quote:
            raise ValueError(self.text[start:])
        return self.text[start:self.pos], "".join(value), nested

    def tokens(self, end=""):
        items = []
        documents = []
        cases = []
        head = True
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            pattern = cases and cases[-1] == "pattern"
            if ch == end and not pattern:
                self.pos += 1
                return items
            if ch == "#":
                self.pos = self.text.find("\n", self.pos)
                if self.pos < 0:
                    self.pos = len(self.text)
                continue
            if ch.isspace() and ch != "\n":
                self.pos += 1
                continue
            match = OPERATORS.match(self.text, self.pos)
            if not match:
                token = self.word()
                if token[0] == "case" and head and not pattern:
                    cases.append("subject")
                elif cases and cases[-1] == "subject":
                    cases[-1] = "in"
                elif cases and cases[-1] == "in" and token[0] == "in":
                    cases[-1] = "pattern"
                elif cases and token[0] == "esac" and head:
                    cases.pop()
                elif pattern:
                    continue
                if re.fullmatch(r"[0-9]+", token[0]) and self.text.startswith(("<", ">"), self.pos):
                    continue
                if token[0] != "\\\n":
                    items.append(token)
                    head = next_is_command(head, token)
                continue
            op = match.group()
            self.pos = match.end()
            if pattern and op in ("(", "|"):
                continue
            if pattern and op == ")":
                cases[-1] = "body"
                items.append((";", ";", []))
                head = True
                continue
            if cases and op == ";" and items and items[-1][0] == ";":
                cases[-1] = "pattern"
            if op == ")":
                raise ValueError(op)
            if op == "(":
                items.append((op, "", [self.tokens(")")]))
            elif op in ("<<", "<<-"):
                while self.text[self.pos:self.pos+1] in (" ", "\t"):
                    self.pos += 1
                raw, delimiter, _ = self.word()
                if not raw:
                    raise ValueError(op)
                documents.append((len(items), delimiter, op == "<<-"))
                items.append((op, "", []))
            else:
                items.append((op, op, []))
            head = next_is_command(head, items[-1])
            if op == "\n":
                for index, delimiter, tabs in documents:
                    pattern = (r"^\t*" if tabs else "^") + re.escape(delimiter) + "$"
                    close = re.compile(pattern, re.M).search(self.text, self.pos)
                    if not close:
                        raise ValueError("<< " + delimiter)
                    items[index] = ("<<<", self.text[self.pos:close.start()], [])
                    self.pos = close.end()
                documents.clear()
        if end or documents:
            raise ValueError(self.text[-80:])
        return items


def jobs(tokens):
    stack = []
    job = []
    head = True
    for token in tokens:
        raw = token[0]
        at_start = head
        head = next_is_command(at_start, token)
        if raw == "\n" and job and job[-1][0] in ("|", "|&", "&&", "||"):
            continue
        if at_start and raw in ("for", "while", "until", "{", "if", "case"):
            stack.append((job, raw, {"{": "}", "if": "fi", "case": "esac"}.get(raw, "done")))
            job = []
            continue
        if at_start and stack and raw == stack[-1][2]:
            body = job
            job, opener, _ = stack.pop()
            token = ("compound", opener, [body])
        elif at_start and stack and raw in ("do", "then", "else", "elif"):
            continue
        elif not stack and raw in (";", "&", "\n"):
            if job:
                yield job, raw == "&"
            job = []
            continue
        job.append(token)
    if stack:
        raise ValueError(stack[-1][1])
    if job:
        yield job, False


def unwrap(args, background):
    while args:
        name = args[0].rsplit("/", 1)[-1]
        if re.match(r"^\w+=", args[0]) or name in ("!", "command", "exec", "time"):
            args = args[1:]
        elif name in ("env", "nice", "setsid", "timeout", "nohup", "sudo", "xargs"):
            background = background or name == "nohup"
            args = args[1:]
            takes_value = {
                "sudo": ("-u", "-g", "--user", "--group", "-C", "-D"),
                "xargs": ("-I", "-n", "-P", "-L", "-s", "-d", "-a"),
                "nice": ("-n", "--adjustment"),
                "timeout": ("-k", "-s", "--kill-after", "--signal"),
            }.get(name, ())
            while args and args[0].startswith("-"):
                args = args[2:] if args[0] in takes_value else args[1:]
            if name == "timeout":
                args = args[1:]
        else:
            break
    return args, background


def simple(tokens, background, finite, functions, upstream):
    if (len(tokens) == 3 and tokens[1][:3] == ("(", "", [[]])
            and tokens[2][:2] == ("compound", "{")):
        functions[tokens[0][1]] = tokens[2][2][0]
        return
    args = []
    scripts = []
    redirect = ""
    for raw, value, nested in tokens:
        for group in nested:
            in_finite_loop = finite
            if raw == "compound":
                if background and value in ("while", "until"):
                    return value
                if value == "for":
                    if not group or group[0][0] == "(":
                        if background:
                            return "for (("
                    else:
                        in_finite_loop = bool(background)
                        group = group[1:]
            reason = inspect_jobs(group, background, in_finite_loop, functions.copy())
            if reason:
                return reason
        if redirect:
            if redirect == "<<<":
                scripts.append(value)
            redirect = ""
        elif raw == "<<<" and value != raw:
            scripts.append(value)
        elif raw.startswith(("<", ">", "&>")):
            redirect = raw
        elif raw not in ("(", "compound"):
            args.append(value)
    if not args:
        return
    args, background = unwrap(args, background)
    if not args:
        return
    name = args[0].rsplit("/", 1)[-1]
    if args[0] in functions:
        scope = functions.copy()
        return inspect_jobs(scope.pop(args[0]), background, finite, scope)
    if name == "eval":
        scripts = [" ".join(args[1:])]
    elif name in ("bash", "sh", "dash", "zsh", "ksh"):
        if upstream and not scripts and all(arg.startswith("-") for arg in args[1:]):
            source, _ = unwrap([token[1] for token in upstream], False)
            if source and source[0].rsplit("/", 1)[-1] == "echo":
                words = source[2:] if source[1:2] == ["-n"] else source[1:]
                scripts.append(" ".join(words))
        options = iter(enumerate(args[1:], 1))
        read_stdin = False
        for i, option in options:
            if option in ("-", "--") or not option.startswith(("-", "+")):
                has_script = option not in ("-", "--") or i + 1 < len(args)
                if has_script and not read_stdin:
                    scripts.clear()
                break
            if re.fullmatch(r"-[a-zA-Z]*s[a-zA-Z]*", option):
                read_stdin = True
            if option in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                next(options, None)
                continue
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", option):
                script_index = i + 1
                if args[script_index:script_index + 1] == ["--"]:
                    script_index += 1
                if script_index >= len(args):
                    raise ValueError(option)
                scripts = [args[script_index]]
                break
    else:
        scripts = []
    for script in scripts:
        reason = inspect_jobs(Shell(script).tokens(), background, finite)
        if reason:
            return reason
    if background:
        if name in ("watch", "while", "until", "for"):
            return name
        if finite:
            return "for … " + name if name in ("sleep", "wait") else None
        if name.startswith("python") or name == "coordinator.py":
            for script, action in zip(args, args[1:]):
                if script.rsplit("/", 1)[-1] == "coordinator.py" and action in ("status", "watch"):
                    return "coordinator.py " + action


def inspect_jobs(tokens, inherited, finite=False, functions=None):
    if functions is None:
        functions = {}
    for job, asynchronous in jobs(tokens):
        background = inherited or asynchronous
        part = []
        upstream = []
        for token in job + [(";", ";", [])]:
            raw = token[0]
            if raw in SEPARATORS:
                reason = simple(part, background, finite, functions, upstream)
                if reason:
                    return reason
                upstream = part if raw in ("|", "|&") else []
                part = []
            else:
                part.append(token)


def product_watch(command):
    if re.search(r"[;&|<>()`$\n]", command):
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if len(args) < 6 or args[:2] != ["python3", "-I"] or args[3] != "watch":
        return False
    if not re.fullmatch(r"(?:/(?:[^/]+/)*)?\.herdr-tracks/app/use/coordinator\.py", args[2].removeprefix("./")):
        return False
    flags = set()
    i = 4
    while i < len(args):
        if args[i] in ("--all", "--stuck"):
            flags.add(args[i])
            i += 1
        elif args[i] in ("--state", "--ws", "--box", "--config", "--machine", "--stuck-after"):
            if i + 1 == len(args) or args[i + 1].startswith("-"):
                return False
            i += 2
        else:
            return False
    return flags == {"--all", "--stuck"} and "--state" in args


def main(event):
    tool = event.get("tool_name")
    options = event.get("tool_input") or {}
    command = options.get("command", "").strip()
    if tool not in ("Monitor", "Bash"):
        return 0
    background = tool == "Monitor" or bool(options.get("run_in_background"))
    if not background and not re.search(r"(?<![&<>|])&(?![&>])|\b(?:nohup|setsid|coproc)\b", command):
        return 0
    polling = re.search(r"\b(?:while|until|watch|coordinator\.py)\b", command)
    if not polling and not re.search(r"\bfor\b", command):
        return 0
    if product_watch(command):
        return 0
    try:
        reason = inspect_jobs(Shell(command).tokens(), background)
    except (ValueError, RecursionError) as error:
        if not polling:
            return 0
        reason = f"無法解析 {str(error)[:80]}"
    if reason:
        print(f"偵測到 {reason}，派工監看請單獨執行 {WATCH} --state .box/coord/state.json --ws .", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
