import json
from pathlib import Path
from unittest.mock import patch

import _paths
import coordinator
from init_helpers import fake_gh_login
from test_coordinator import FakeHerdr
from test_herdr_space import DispatchCase


def setUpModule():
    fake_gh_login()


class LeadSuccessDraft(DispatchCase):
    def dispatch_draft(self, starts):
        fallback = FakeHerdr()
        self.keys, self.prompts, self.observed = [], [], []
        draft = ""

        def run(argv):
            nonlocal draft
            if argv[:2] == ["agent", "prompt"]:
                draft = argv[3]
                self.prompts.append(draft)
                return 0, ""
            if argv[:2] == ["agent", "read"]:
                rule = "─" * 72
                return 0, f"{rule}\n❯ {draft}\n{rule}\nCtx 0%"
            if argv[:2] == ["agent", "send-keys"]:
                self.keys.extend(argv[3:])
                if starts and "enter" in self.keys:
                    draft = ""
                return 0, ""
            if argv[:2] == ["agent", "get"] and self.prompts:
                fallback.status = "working" if starts and self.keys else "idle"
                self.observed.append(fallback.status)
            return fallback(argv)

        def launch(issue, config, workspace, cwd, user, **kwargs):
            coordinator.dispatch(issue, run, cwd, workspace=workspace, box=kwargs["box"])
            return coordinator.lead_name(issue, kwargs["box"])

        with patch("time.sleep"):
            return coordinator.main(["dispatch", *self.args, "--state", str(Path(self.tmp, "state.json"))],
                                    run=run, launcher=launch, now=100)

    def test_success_with_draft_requires_working_after_enter(self):
        self.assertEqual(self.dispatch_draft(True), 0, self.out.getvalue())
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.keys, ["enter"])
        self.assertIn("working", self.observed)

    def test_success_with_persistent_draft_reports_failure(self):
        self.assertNotEqual(self.dispatch_draft(False), 0, self.out.getvalue())
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.keys, ["enter"])
        self.assertEqual(self.observed[-1:], ["idle"])
        error = json.loads(self.out.getvalue().splitlines()[0])["error"]
        self.assertIn("i7-claude-lead", error)
        self.assertIn("agent_prompt_stalled", error)
