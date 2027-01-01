import json
import os
from pathlib import Path
from unittest.mock import patch

from test_lead_auto_roles import AutoCase
import roles


class PinCase(AutoCase):
    def order(self, **priority):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = priority
        settings.write_text(json.dumps(policy))

    def command(self, action, *extra):
        Path(self.tmp, "c.toml").write_text('[roles]\ncoding="codex"\ncode_review="codex"\n')
        args = [action, "--ws", str(self.root.parent), "--config", str(Path(self.tmp, "c.toml")),
                "--reason", "人工調整", "--quota", json.dumps(dict(codex=90, agy=70, claude=80)), *extra]
        with patch.dict(os.environ, HERDR_TRACKS_ROLE="coordinator"):
            self.assertEqual(roles.main(args), 0)

    def stop_at(self, role):
        answer = self.answer

        def stop(argv):
            if argv[argv.index("--name") + 1].endswith(role):
                raise KeyboardInterrupt
            return answer(argv)

        self.answer = stop
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp)
        self.answer = answer
        return self.calls[-1]


class PinReleaseTest(PinCase):
    def test_restore_resumes_priority(self):
        self.update(90)
        self.order(code_review=["claude", "codex", "agy"])
        self.command("switch", "--changes", json.dumps(dict(code_review="agy")))
        self.assertEqual(self.stop_at("-review-spec"), ("review-spec", "agy"))
        self.command("restore")
        self.assertEqual(self.stop_at("-review-spec"), ("review-spec", "claude"))
