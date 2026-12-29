import json
import os
from pathlib import Path
import shlex
import shutil
import unittest
from unittest.mock import patch

from test_accept_replay import ReplayRepo, red_message
from test_go_lint import FAIL, lint

ARGS = ["./calc", "-run", "^TestSum$", "-count=1", "-tags", "unit,integration"]


def run_pair(case, *, module=False, wrapper=True, explicit=False):
    repo = ReplayRepo(case)
    root = Path(repo.root)
    script = root / ".track/go_test.sh"
    script.parent.mkdir()
    log = root / "calls"
    for tool in ("git", "bash"):
        (root / tool).symlink_to(shutil.which(tool))
    script.write_text(f"""#!/bin/bash
printf '%s\\n' "$PWD" "$@" >> {shlex.quote(str(log))}
if [[ -f calc/sum.go ]]; then
    echo 'ok calc'
    exit 0
fi
echo '{FAIL}'
exit 1
""")
    script.chmod(0o755)
    config = root / "config.toml"
    if wrapper:
        config.write_text("[test]\ngo_command = " + json.dumps(["bash", str(script)]))
    else:
        config.write_text("")
        (root / "go").symlink_to(script)
    prefix = "module/" if module else ""
    command = ["bash", str(script)] if explicit else ["go", "test"]
    line = ("cd module && " if module else "") + shlex.join(command + ARGS)
    repo.write(prefix + "calc/sum_test.go", "package calc\n", repo.wt)
    red = repo.commit(red_message(line, FAIL), repo.wt)
    repo.green(red, rel=prefix + "calc/sum.go", body="package calc\n")
    with patch.dict(os.environ, PATH=str(root), HERDR_TRACKS_CONFIG=str(config)):
        if explicit:
            case.assertEqual(lint(line, FAIL).returncode, 1)
        status, output = repo.replay()
    if explicit:
        case.assertNotEqual(status, 0, output)
        case.assertFalse(log.exists(), output)
        return
    case.assertEqual(status, 0, output)
    args = ARGS if wrapper else ["test", *ARGS]
    calls = log.read_text().splitlines()
    case.assertEqual(len(calls), 2 * (len(args) + 1))
    for start in (0, len(args) + 1):
        cwd = Path(calls[start])
        case.assertTrue(cwd.is_relative_to(Path(repo.box).resolve()), cwd)
        if module:
            case.assertEqual(cwd.name, "module")
        case.assertEqual(calls[start + 1:start + 1 + len(args)], args)


class ScriptReplay(unittest.TestCase):
    def test_configured_script(self):
        run_pair(self)

    def test_explicit_script_rejected(self):
        run_pair(self, explicit=True)
