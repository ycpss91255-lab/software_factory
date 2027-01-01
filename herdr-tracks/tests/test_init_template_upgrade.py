import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init
import use_check

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path("skills/tdd-workflow-init/templates/github")
FEATURE = "ISSUE_TEMPLATE/01-feature.yml"
PR = "pull_request_template.md"
ITEM = "issue-pr-templates"


def interrupted_update(case, name, action, registry=None):
    target = Path(case.ws) / ("AGENTS.md" if name == "ws-harness" else ".github/" + PR)
    replace = os.replace

    def fail_write(src, dst, **kwargs):
        if Path(dst) == target:
            raise PermissionError("update denied")
        return replace(src, dst, **kwargs)

    with patch.object(os, "replace", fail_write):
        plan = init.run(case.ws, home=case.home, only=[name], consent=True, registry=registry,
                        dry_run=False, apply_only=[] if action == "declined" else [name])
    row = plan["items"][0]
    case.assertEqual(row["action"], action, row)
    if action == "failed":
        case.assertIn("update denied", row["detail"])


class UpdateMarkerTest(WsCase):
    def test_incomplete_update_blocks_use_until_retry(self):
        for name, target in (("ws-harness", "AGENTS.md"), (ITEM, ".github/" + PR)):
            for action in ("declined", "failed"):
                with self.subTest(name=name, action=action):
                    args = dict(home=self.home, only=[name], dry_run=False, consent=True)
                    self.assertEqual(init.run(self.ws, **args)["items"][0]["state"], "done")
                    self.assertNotIn(name, use_check.check(self.ws)["missing"])
                    (Path(self.ws) / target).unlink()
                    interrupted_update(self, name, action)
                    state = init.load_marker(self.ws)["items"][name]["state"]
                    missing = use_check.check(self.ws)["missing"]
                    with self.subTest(stage="marker"):
                        self.assertNotEqual(state, "done")
                    with self.subTest(stage="preflight"):
                        self.assertIn(name, missing)
                    self.assertEqual(init.run(self.ws, **args)["items"][0]["action"], "applied")
                    self.assertEqual(init.load_marker(self.ws)["items"][name]["state"], "done")
                    self.assertNotIn(name, use_check.check(self.ws)["missing"])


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

    def bump_version(self):
        contract = self.release / "herdr-tracks/shared/init_contract.py"
        with contract.open("a", encoding="utf-8") as stream:
            stream.write(f"\nREQUIRED_ITEMS[{ITEM!r}] += 1\n")

    def install_crlf_checkout(self):
        (self.source / PR).write_bytes(b"first\nbody\n")
        self.apply_templates()
        target = self.target / PR
        target.write_bytes(b"first\r\nbody\r\n")
        return target

    def check_interrupted_version(self, *actions, legacy=False):
        self.assertEqual(self.apply_templates()["state"], "done")
        if legacy:
            path = Path(init.marker_path(self.ws))
            marker = json.loads(path.read_text(encoding="utf-8"))
            marker["items"][ITEM].pop("fingerprint", None)
            path.write_text(json.dumps(marker), encoding="utf-8")
        target = self.target / PR
        original = target.read_bytes()
        item = next(i for i in init.items() if i.name == ITEM)
        upgrade = dataclasses.replace(item, version=item.version + 1)
        for action in actions:
            if action == "manual":
                target.write_bytes(b"local edit\n")
            else:
                target.unlink()
            interrupted_update(self, ITEM, action, registry=[upgrade])
            target.write_bytes(original)
        changed = original + b"\nNew release\n"
        (self.source / PR).write_bytes(changed)
        with self.subTest("same version"):
            self.assertEqual(self.apply_templates(expected=1)["action"], "failed")
            self.assertEqual(target.read_bytes(), original)
        self.bump_version()
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual(target.read_bytes(), changed)

    def test_version_after_failed_update(self):
        self.check_interrupted_version("failed")

    def test_version_after_declined_update(self):
        self.check_interrupted_version("declined")

    def test_version_after_conflict(self):
        self.check_interrupted_version("manual")

    def test_version_after_repeated_interruptions(self):
        self.check_interrupted_version("manual", "failed", "declined")

    def test_legacy_marker_version_after_failed_update(self):
        self.check_interrupted_version("failed", legacy=True)

    def test_legacy_marker_version_after_declined_update(self):
        self.check_interrupted_version("declined", legacy=True)

    def test_legacy_marker_version_after_conflict(self):
        self.check_interrupted_version("manual", legacy=True)

    def test_changed_pr_requires_version_bump(self):
        original = (self.source / PR).read_bytes()
        self.assertEqual(self.apply_templates()["state"], "done")
        changed = original + b"\nNew release\n"
        (self.source / PR).write_bytes(changed)
        with self.subTest("version"):
            self.apply_templates(expected=1)
        self.assertEqual((self.target / PR).read_bytes(), original)
        self.bump_version()
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual((self.target / PR).read_bytes(), changed)

    def test_marker_without_fingerprint_requires_version_bump(self):
        original = (self.source / PR).read_bytes()
        self.apply_templates()
        path = Path(self.ws) / ".herdr-tracks/init.json"
        marker = json.loads(path.read_text(encoding="utf-8"))
        marker["items"][ITEM].pop("fingerprint", None)
        path.write_text(json.dumps(marker), encoding="utf-8")
        changed = original + b"\nNew release\n"
        (self.source / PR).write_bytes(changed)
        with self.subTest("version"):
            self.apply_templates(expected=1)
        self.assertEqual((self.target / PR).read_bytes(), original)
        self.bump_version()
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual((self.target / PR).read_bytes(), changed)

    def test_crlf_checkout_matches_current_template(self):
        target = self.install_crlf_checkout()
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual(target.read_text(encoding="utf-8"), "first\nbody\n")

    def test_crlf_checkout_upgrades_installed_template(self):
        target = self.install_crlf_checkout()
        (self.source / PR).write_bytes(b"second\nbody\n")
        self.bump_version()
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual(target.read_text(encoding="utf-8"), "second\nbody\n")

    def test_upgrade_tracks_installed_content_across_releases(self):
        for name in (FEATURE, PR):
            (self.source / name).write_bytes(b"first release\n" + (self.source / name).read_bytes())
        self.apply_templates()
        for name in (FEATURE, PR):
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes())
            (self.source / name).write_bytes(b"second release\n" + (ROOT / TEMPLATES / name).read_bytes())
        self.bump_version()
        self.assertEqual(self.apply_templates()["state"], "done")
        for name in (FEATURE, PR):
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes())
        mine = b"custom PR template\n"
        (self.target / PR).write_bytes(mine)
        (self.source / PR).write_bytes(b"third release\n")
        self.bump_version()
        conflict = self.apply_templates(expected=3)
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn(PR, conflict["diff"])
        self.assertEqual((self.target / PR).read_bytes(), mine)
        (self.target / PR).write_bytes(b"second release\n" + (ROOT / TEMPLATES / PR).read_bytes())
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual((self.target / PR).read_bytes(), b"third release\n")

    def test_upgrade_unrecorded_release_preserves_local_edits(self):
        legacy = (
            "name: 功能或自動化\n"
            "description: 新增或改變行為的需求（有行為變更，要先紅後綠）\n"
            "title: \"[功能] \"\n"
            "labels: [\"enhancement\"]\n"
            "body:\n"
            "  - type: textarea\n"
            "    id: goal\n"
            "    attributes:\n"
            "      label: 任務目標\n"
            "      description: 一句話說明要達成什麼。\n"
            "    validations:\n"
            "      required: true\n"
            "  - type: textarea\n"
            "    id: content\n"
            "    attributes:\n"
            "      label: 內容\n"
            "      description: 做什麼；大型 issue 改開 parent／sub-issue（見 issue-scope）。\n"
            "    validations:\n"
            "      required: true\n"
            "  - type: textarea\n"
            "    id: seams\n"
            "    attributes:\n"
            "      label: Test seams\n"
            "      description: 寫程式之前先約定要測的公開介面；每個 seam 一行，格式「介面｜抓得到：…｜抓不到：…」，三個欄位都必填。\n"
            "      placeholder: \"- demo.run(x)｜抓得到：輸入輸出對應、空輸入｜抓不到：效能與並行\"\n"
            "    validations:\n"
            "      required: true\n"
            "  - type: textarea\n"
            "    id: acceptance\n"
            "    attributes:\n"
            "      label: 驗收標準\n"
            "      description: 每行一個可驗證的條件，用核取方塊。\n"
            "      placeholder: \"- [ ] <可驗證的條件>\"\n"
            "    validations:\n"
            "      required: true\n"
            "  - type: textarea\n"
            "    id: related\n"
            "    attributes:\n"
            "      label: 相關\n"
            "      description: 一定要寫上層 issue，例如「- 上層：#141」。\n"
            "      placeholder: \"- 上層：#<parent>\"\n"
            "    validations:\n"
            "      required: true\n"
        ).encode("utf-8")
        shutil.copytree(self.source, self.target)
        feature = self.target / FEATURE
        mine = legacy.replace(b"name: ", b"name: local ")
        feature.write_bytes(mine)
        conflict = self.apply_templates(expected=3)
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn(FEATURE, conflict["diff"])
        self.assertEqual(feature.read_bytes(), mine)
        feature.write_bytes(legacy)
        current = (self.source / FEATURE).read_bytes()
        self.assertNotEqual(legacy, current)
        self.assertEqual(self.apply_templates()["state"], "done")
        self.assertEqual(feature.read_bytes(), current)
        marker = json.loads((Path(self.ws) / ".herdr-tracks/init.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["items"][ITEM]["state"], "done")
