from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from init_helpers import WsCase, init
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import commit_lint
import test_handoff_since


NAME = "commit-lint-since"


class CommitLintSinceTest(WsCase):
    handoff_gate = test_handoff_since.HandoffSince.gate

    def setUp(self):
        super().setUp()
        init.reset_registry()
        self.addCleanup(init.reset_registry)
        self.path = Path(self.ws, ".herdr-tracks/settings/commit_lint_since.json")
        self.path.parent.mkdir(parents=True)
        self.path.with_name("target_dir.json").write_text(
            json.dumps({"key": "target_dir", "value": "project"}), encoding="utf-8")
        self.repo = Path(self.ws, "project")
        self.remote = Path(self.tmp, "origin")
        for repo in (self.repo, self.remote):
            repo.mkdir()
            self.git(repo, "init", "-b", "main")
        self.git(self.repo, "remote", "add", "origin", str(self.remote))
        self.commit(self.repo, "local only")
        tag = self.commit(self.remote, "tag only")
        self.git(self.remote, "tag", "release", tag)
        self.first = self.commit(self.remote, "first")
        self.second = self.commit(self.remote, "second")
        high, low = sorted([self.first, self.second], reverse=True)
        self.git(self.remote, "branch", "a", high)
        self.git(self.remote, "branch", "b", low)

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    def commit(self, repo, message):
        self.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-m", message)
        return self.git(repo, "rev-parse", "HEAD")

    def cli(self, *args, agent=""):
        return subprocess.run(
            [sys.executable, "-I", init.__file__, "--ws", self.ws, "--home", self.home,
             "--only", NAME, *args], env=dict(os.environ, HERDR_TRACKS_AGENT=agent),
            capture_output=True, text=True, input="")

    def apply(self):
        self.assertIn(NAME, [item.name for item in init.items()])
        return init.run(self.ws, home=self.home, only=[NAME], dry_run=False, consent=True)["items"][0]

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def snapshot_heads(self):
        data = self.read()
        if data["version"] >= 2:
            self.assertIsInstance(data.pop("since"), str)
        return data

    def test_snapshot_requires_consent_and_contains_only_sorted_unique_remote_heads(self):
        refused = self.cli("--apply", "--yes", agent="1")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("HERDR_TRACKS_AGENT", refused.stderr)
        self.assertFalse(self.path.exists())
        plan = self.cli()
        self.assertFalse(self.path.exists())
        self.assertEqual(plan.returncode, 3, plan.stdout + plan.stderr)
        self.assertIn(NAME, plan.stdout)
        result = self.cli("--apply", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = self.snapshot_heads()
        self.assertIs(type(data["version"]), int)
        self.assertEqual(data, {"version": data["version"], "shas": sorted([self.first, self.second])})


    def test_refresh_only_after_version_upgrade(self):
        self.assertEqual(self.apply()["state"], "done")
        original = self.path.read_bytes()
        data = self.snapshot_heads()
        latest = self.commit(self.remote, "later")
        self.assertEqual(self.apply()["state"], "done")
        self.assertEqual(self.path.read_bytes(), original)
        old = dict(data, version=data["version"] - 1)
        self.path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(self.apply()["state"], "done")
        self.assertEqual(self.snapshot_heads(), dict(data, shas=sorted([self.first, self.second, latest])))


    def test_invalid_snapshot_conflicts_without_overwrite(self):
        self.assertEqual(self.apply()["state"], "done")
        data = self.read()
        invalid = [
            dict(data, version=value) for value in (True, str(data["version"]), 1.5)
        ] + [
            dict(data, shas=value) for value in
            (self.first, [self.first, "a" * 39], ["a" * 41], ["z" * 40], [None])
        ]
        for raw in ["{", "{}", *map(json.dumps, invalid)]:
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8")
                self.assertEqual(self.apply()["state"], "conflict")
                self.assertEqual(self.path.read_text(encoding="utf-8"), raw)


    def test_remote_failure_explains_missing_snapshot_without_writing(self):
        self.git(self.repo, "remote", "set-url", "origin", str(self.remote / "absent"))
        row = self.apply()
        self.assertFalse(self.path.exists())
        self.assertEqual(row["state"], "missing")
        self.assertRegex(row["detail"], r"(?i)fatal|failed|cannot|unable|could not|error|失敗|無法|錯誤|不存在")

    def test_snapshot_records_the_rule_version_accepted_by_the_gate(self):
        self.assertEqual(self.apply()["state"], "done")
        self.assertEqual(self.read()["version"], commit_lint.COMMIT_LINT_SINCE_VERSION)

    def test_outdated_snapshot_is_kept_until_the_remote_can_be_read(self):
        outdated = json.dumps({"version": 0, "shas": [self.first]})
        self.path.write_text(outdated, encoding="utf-8")
        plan = self.cli()
        self.assertEqual(plan.returncode, 3, plan.stdout + plan.stderr)
        self.assertEqual(self.path.read_text(encoding="utf-8"), outdated)
        absent = str(self.remote / "absent")
        self.git(self.repo, "remote", "set-url", "origin", absent)
        row = self.apply()
        self.assertEqual(row["state"], "missing")
        self.assertIn(absent, row["detail"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), outdated)

    def test_handoff_written_before_the_recorded_upgrade_passes_the_gate(self):
        written = (datetime.now(timezone.utc) - timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.path.write_text(json.dumps({"version": 1, "shas": [self.first]}), encoding="utf-8")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.ws)
        self.assertEqual(self.handoff_gate(written)["status"], "fail")
        self.assertEqual(self.apply()["state"], "done")
        result = self.handoff_gate(written)
        self.assertEqual(result["status"], "pass", result["detail"])
        self.assertEqual(self.handoff_gate("2999-01-01T00:00:00Z")["status"], "fail")
