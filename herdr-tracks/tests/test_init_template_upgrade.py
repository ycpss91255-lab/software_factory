import json
import shutil
import subprocess
import sys
from pathlib import Path

from init_helpers import WsCase

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path("skills/tdd-workflow-init/templates/github")
FEATURE = "ISSUE_TEMPLATE/01-feature.yml"
PR = "pull_request_template.md"
ITEM = "issue-pr-templates"


class TemplateUpgradeTest(WsCase):
    def setUp(self):
        super().setUp()
        self.release = Path(self.tmp) / "release"
        for folder in ("herdr-tracks", "skills"):
            shutil.copytree(ROOT / folder, self.release / folder,
                            ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.source = self.release / TEMPLATES
        self.target = Path(self.ws) / ".github"

    def apply_templates(self, expected=0):
        result = subprocess.run(
            [sys.executable, "-I", self.release / "herdr-tracks/init/init.py",
             "--ws", self.ws, "--home", self.home, "--only", ITEM, "--apply", "--yes", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return json.loads(result.stdout)["items"][0]

    def test_upgrade_tracks_installed_content_across_releases(self):
        for name in (FEATURE, PR):
            (self.source / name).write_bytes(b"first release\n" + (self.source / name).read_bytes())
        self.apply_templates()
        for name in (FEATURE, PR):
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes())
            (self.source / name).write_bytes(b"second release\n" + (ROOT / TEMPLATES / name).read_bytes())
        self.assertEqual(self.apply_templates()["state"], "done")
        for name in (FEATURE, PR):
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes())
        mine = b"custom PR template\n"
        (self.target / PR).write_bytes(mine)
        (self.source / PR).write_bytes(b"third release\n")
        conflict = self.apply_templates(expected=3)
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn(PR, conflict["diff"])
        self.assertEqual((self.target / PR).read_bytes(), mine)
        (self.target / PR).write_bytes(b"second release\n" + (ROOT / TEMPLATES / PR).read_bytes())
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual((self.target / PR).read_bytes(), b"third release\n")
