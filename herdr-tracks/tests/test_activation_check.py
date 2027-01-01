import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths
import use_check
import ws_harness
from init_helpers import CHAIN_TOML, WsCase, complete_marker, fake_gh_env


class ActivationCheck(WsCase):
    def test_pending_hook_reports_dependency_and_blocks_when_closed(self):
        complete_marker(self.ws)
        root = _paths.tmpdir()
        cfg = Path(root, "chain.toml")
        cfg.write_text('[forge]\nrepo="o/r"\n' + CHAIN_TOML)
        env = fake_gh_env(root, """#!/bin/sh
case "$1 $2" in
"auth token") echo "$4" ;;
"api user") echo "$GH_TOKEN" ;;
"issue view")
    [ "$3" = 240 ] || exit 1
    case " $* " in
        *" --jq "*|*" -q "*) echo "$ISSUE_STATE" ;;
        *) printf '{"state":"%s"}\\n' "$ISSUE_STATE" ;;
    esac ;;
*) exit 1 ;;
esac
""")
        for state, expected in (("OPEN", 0), ("CLOSED", 6)):
            with self.subTest(state=state), patch.dict(os.environ, env, ISSUE_STATE=state):
                stream = io.StringIO()
                with patch.dict(ws_harness.HOOK_DEPLOYMENTS, {"pending.py": "待 #240"}), redirect_stdout(stream):
                    rc = use_check.main(["--ws", self.ws, "--config", str(cfg)])
                result = json.dumps(json.loads(stream.getvalue()), ensure_ascii=False)
                self.assertEqual(rc, expected, result)
                self.assertIn("pending.py", result)
                self.assertIn("#240", result)
