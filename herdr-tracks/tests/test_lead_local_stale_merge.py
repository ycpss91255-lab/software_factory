import json
import subprocess
import unittest
from pathlib import Path

import _paths  # noqa: F401
import lead
import lead_run
from test_cap_decision import BUILDER
from test_lead_run import GOOD_BUILD, make, ok
from test_lead_run_sync_limit import BehindIO
from test_merge_base import Repo
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names, val

PATH = "tests/test_shared.py"
COMMON = "def test_common():\n    assert 1 == 1\n"
OURS = "\ndef test_feature():\n    assert 2 == 2\n"
THEIRS = "\ndef test_base():\n    assert 3 == 3\n"
LATER = "\ndef test_later():\n    assert 4 == 4\n"


class StaleMergeTest(Repo):
    def setUp(self):
        super().setUp()
        self.git(self.src, "branch", "-m", "feat/582-x", "feat/7-demo")
        self.advance_base(PATH, COMMON)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, PATH, COMMON + OURS)
        self.commit(self.wt, "test(x): premise — 調整前提（#7）\n\n原因：更新資料")
        self.put(self.tmp, "cfg.toml", '[forge.accounts]\nbuilder = "bld"\ntest_writer = "tw-acct"\n')
        self.io = BehindIO()
        self.io.conflicts = 1
        self.io.head = self.head()
        self.drive = chain_drive()
        self.synced = []
        self.runner, _, _ = make(self.tmp, drive=self.dispatch, io=self.io, resolved=CHAIN, ws=self.ws,
                                 patch_id_fn=lambda: self.io.head)
        Path(self.runner.wt_path).parent.mkdir(parents=True)
        self.git(self.src, "worktree", "move", self.wt, self.runner.wt_path)
        self.wt = self.runner.wt_path
        self.runner.config = self.cfg
        self.runner.sh = self.shell
        self.runner.bind(self.io)

    def shell(self, argv, timeout=None, cwd=None):
        if argv[0] != "git" and not any(str(a).endswith("merge_base.py") for a in argv):
            return 0, ""
        done = subprocess.run(argv, cwd=self.wt, env=self.environ, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout + done.stderr

    def dispatch(self, argv):
        code, out = self.drive(argv)
        name = val(argv, "--name")
        if name == BUILDER and self.io.conflicts == 0:
            return code, json.dumps(ok(self.build())[1], ensure_ascii=False)
        if "test-writer" in name and self.merging():
            self.synced.append(name)
            self.resolve()
            out = json.dumps(ok(dict(WROTE, red_commits=[]))[1], ensure_ascii=False)
        return code, out

    def build(self):
        if not self.synced and not self.merging():
            self.advance_base(PATH, COMMON + THEIRS)
        rc, result, text = self.main()
        if rc == 3:
            return dict(GOOD_BUILD, status="red_conflict", blockers=result["files"])
        if rc:
            return dict(GOOD_BUILD, status="blocked_real", blockers=[text])
        self.io.head = self.head()
        return GOOD_BUILD

    def resolve(self):
        base = self.git(self.wt, "show", f"MERGE_HEAD:{PATH}") + "\n"
        self.put(self.wt, PATH, COMMON + OURS + base.removeprefix(COMMON))
        self.git(self.wt, "add", PATH)
        if len(self.synced) == 1:
            self.advance_base(PATH, COMMON + THEIRS + LATER)

    def test_target_moving_during_handoff_is_merged_again_by_the_same_writer(self):
        result = lead.run_issue(7, self.io)
        self.assertEqual(lead_run.exit_code(result["status"]), 0, self.io.records[-1]["body"])
        self.assertEqual(self.io.held, set())
        self.assertEqual(len(self.synced), 2, names(self.drive))
        self.assertEqual(len(set(self.synced)), 1)
        self.assertEqual(self.parents()[1], self.git(self.wt, "rev-parse", "origin/agent"))
        self.assertEqual(self.git(self.wt, "show", f"HEAD:{PATH}"), (COMMON + OURS + THEIRS + LATER).strip())


if __name__ == "__main__":
    unittest.main()
