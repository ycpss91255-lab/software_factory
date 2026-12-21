import json
import shutil
import subprocess
import sys
from pathlib import Path

from init_helpers import WsCase
from test_init_template_legacy_coverage import LEGACY_BUG

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path("skills/tdd-workflow-init/templates/github")
BUG = "ISSUE_TEMPLATE/02-bug.yml"
FEATURE = "ISSUE_TEMPLATE/01-feature.yml"
PR = "pull_request_template.md"
ITEM = "issue-pr-templates"


def crlf(data):
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


class TemplateCrlfCoverageTest(WsCase):
    def setUp(self):
        super().setUp()
        self.target = Path(self.ws) / ".github"
        shutil.copytree(ROOT / TEMPLATES, self.target)

    def apply_templates(self, expected=0):
        result = subprocess.run(
            [sys.executable, "-I", ROOT / "herdr-tracks/init/init.py",
             "--ws", self.ws, "--home", self.home, "--only", ITEM, "--apply", "--yes", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return json.loads(result.stdout)["items"][0]

    def test_crlf_unmodified_not_listed_beside_real_edit(self):
        pr = self.target / PR
        feature = self.target / FEATURE
        pr.write_bytes(crlf((ROOT / TEMPLATES / PR).read_bytes()))
        mine = crlf((ROOT / TEMPLATES / FEATURE).read_bytes()).replace(b"name: ", b"name: local ", 1)
        self.assertNotEqual(mine, crlf((ROOT / TEMPLATES / FEATURE).read_bytes()))
        feature.write_bytes(mine)
        conflict = self.apply_templates(expected=3)
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn(FEATURE, conflict["diff"])
        self.assertNotIn(PR, conflict["diff"])
        self.assertEqual(feature.read_bytes(), mine)

    def test_crlf_unrecorded_legacy_template_upgrades(self):
        bug = self.target / BUG
        bug.write_bytes(crlf(LEGACY_BUG.encode("utf-8")))
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual(bug.read_bytes(), (ROOT / TEMPLATES / BUG).read_bytes())
