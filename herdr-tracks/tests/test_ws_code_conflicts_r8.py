import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code
import name_conflicts
import team_layout


def setUpModule():
    fake_gh_login()


class StandaloneConflictCheck(DispatchCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.configure("project")
        table = team_layout.new_table(7, "t1", "w7", None, False, 0.5)
        table.update(slots={"lead": "p1", "builder": "p2"}, column=["builder"])
        team_layout.save_table(str(Path(self.ws, ".box")), 7, table)
        self.agents = []
        self.panes = []
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                if argv[1:3] in (["agent", "list"], ["pane", "list"]):
                    data = {"agents": self.agents, "panes": self.panes}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": data}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def check(self):
        return name_conflicts.main(["--ws", self.ws, "--issue", "7"])

    def check_empty_slot(self, issue, rnd, label, *, slot="tester", workspace="w7",
                         tab="t1", pane="p3", duplicate=False, table_issue=None):
        owner = table_issue or issue
        table = team_layout.new_table(owner, "t1", workspace, None, False, 0.5)
        table["slots"] = {"lead": "p1", slot: "p3"}
        team_layout.save_table(str(Path(self.ws, ".box")), owner, table)
        self.panes = [{"workspace_id": "w7", "tab_id": tab, "pane_id": pane, "label": label}]
        if duplicate:
            self.panes.append(dict(self.panes[0], pane_id="p4"))
        self.err.seek(0)
        self.err.truncate()
        return name_conflicts.main(["--ws", self.ws, "--issue", str(issue), "--round", str(rnd)])

    def test_round_label_requires_own_empty_slot(self):
        label = "sf-i708-tester-r11"
        for mismatch in ({"slot": "builder"}, {"table_issue": 709}, {"pane": "p4"},
                         {"tab": "t2"}, {"workspace": "w8"}, {"duplicate": True}):
            with self.subTest(**mismatch):
                rc = self.check_empty_slot(708, 11, label, **mismatch)
                self.assertEqual(rc, 8, self.err.getvalue())
                report = self.err.getvalue().strip().splitlines()[-1]
                self.assertIn("名稱衝突", report)
                foreign = "p4" if mismatch.get("duplicate") else mismatch.get("pane", "p3")
                self.assertIn(f"{label} @ w7 ({foreign})", report)
                if mismatch.get("duplicate"):
                    self.assertNotIn("(p3)", report)
        self.assertEqual(self.check_empty_slot(708, 11, label), 0, self.err.getvalue())

    def test_empty_reviewer_slot_after_failed_start(self):
        rc = self.check_empty_slot(682, 8, "sf-i682-review-standards-r8", slot="reviewer-standards")
        self.assertEqual(rc, 0, self.err.getvalue())

    def test_writer_r3_empty_pane_matches_only_registered_instance(self):
        table = team_layout.new_table(806, "t1", "w7", None, False, 0.5)
        table["slots"] = {"lead": "p1", "tester#2": "p2", "tester#4": "p4"}
        team_layout.save_table(str(Path(self.ws, ".box")), 806, table)
        label = "sf-i806-test-writer-r3"
        args = ["--ws", self.ws, "--issue", "806", "--writers", "3"]
        self.panes = [{"workspace_id": "w7", "tab_id": "t1", "pane_id": "p4", "label": label}]
        self.assertEqual(name_conflicts.main(args), 0, self.err.getvalue())
        self.panes[0]["pane_id"] = "p2"
        self.assertEqual(name_conflicts.main(args), 8, self.err.getvalue())
        self.assertIn(f"{label} @ w7 (p2)", self.err.getvalue())

    def check_slots(self, slots, labels):
        table = team_layout.new_table(708, "t1", "w7", None, False, 0.5)
        table["slots"] = dict(slots, lead="p1")
        team_layout.save_table(str(Path(self.ws, ".box")), 708, table)
        self.panes = [{"workspace_id": "w7", "tab_id": "t1", "pane_id": pane, "label": label}
                      for pane, label in labels.items()]
        self.err.seek(0)
        self.err.truncate()
        rc = name_conflicts.main(["--ws", self.ws, "--issue", "708", "--round", "11"])
        return rc, self.err.getvalue().strip().splitlines()[-1]

    def test_slot_registered_only_by_another_issue_is_foreign(self):
        label = "sf-i708-tester-r11"
        self.assertIsNone(team_layout.load_table(str(Path(self.ws, ".box")), 708)[0])
        rc = self.check_empty_slot(708, 11, label, table_issue=709)
        self.assertEqual(rc, 8, self.err.getvalue())
        self.assertIn(f"{label} @ w7 (p3)", self.err.getvalue())
        rc, report = self.check_slots({"tester": "p3"}, {"p3": label})
        self.assertEqual(rc, 0, report)

    def test_tester_round_label_on_writer_slot_is_foreign(self):
        slots = {"tester": "p3", "tester#2": "p4"}
        label = "sf-i708-tester-r11"
        rc, report = self.check_slots(slots, {"p3": label, "p4": "sf-i708-test-writer"})
        self.assertEqual(rc, 0, report)
        rc, report = self.check_slots(slots, {"p3": label, "p4": label})
        self.assertEqual(rc, 8, report)
        self.assertIn(f"{label} @ w7 (p4)", report)
        self.assertNotIn("(p3)", report)

    def test_review_round_labels_match_only_their_own_axis(self):
        slots = {"reviewer-spec": "p3", "reviewer-final": "p4"}
        spec, final = "sf-i708-review-spec-r11", "sf-i708-review-final-r11"
        rc, report = self.check_slots(slots, {"p3": spec, "p4": final})
        self.assertEqual(rc, 0, report)
        rc, report = self.check_slots(slots, {"p3": final, "p4": spec})
        self.assertEqual(rc, 8, report)
        self.assertIn(f"{final} @ w7 (p3)", report)
        self.assertIn(f"{spec} @ w7 (p4)", report)

    def test_recorded_coordinator_in_another_workspace_is_allowed(self):
        box = str(Path(self.ws, ".box"))
        table, _ = team_layout.load_table(box, 7)
        table["coordinator_pane"] = "w9:p0"
        team_layout.save_table(box, 7, table)
        self.agents.append({"name": "sf-coordinator", "workspace_id": "w9",
                            "tab_id": "w9:t0", "pane_id": "w9:p0", "cwd": self.tmp})
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w7", HERDR_PANE_ID="p1"):
            self.assertEqual(self.check(), 0, self.err.getvalue())

    def test_legacy_layout_accepts_coordinator_at_ws_root_in_another_workspace(self):
        self.agents.append({"name": "sf-coordinator", "workspace_id": "w9",
                            "tab_id": "w9:t0", "pane_id": "w9:p0", "cwd": self.ws})
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w7", HERDR_PANE_ID="p1"):
            self.assertEqual(self.check(), 0, self.err.getvalue())

    def test_recorded_coordinator_in_another_workspace_is_not_listed_with_namesake(self):
        box = str(Path(self.ws, ".box"))
        table, _ = team_layout.load_table(box, 7)
        table["coordinator_pane"] = "w9:p0"
        team_layout.save_table(box, 7, table)
        own = {"name": "sf-coordinator", "workspace_id": "w9", "tab_id": "w9:t0", "pane_id": "w9:p0",
               "cwd": self.tmp}
        other = dict(own, workspace_id="w8", tab_id="w8:t5", pane_id="w8:p5")
        self.agents.extend([own, other])
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w7", HERDR_PANE_ID="p1"):
            self.assertEqual(self.check(), 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-coordinator @ w8 (w8:p5)", report)
        self.assertNotIn("(w9:p0)", report)

    def test_legacy_layout_does_not_list_ws_root_coordinator_with_namesake(self):
        own = {"name": "sf-coordinator", "workspace_id": "w9", "tab_id": "w9:t0", "pane_id": "w9:p0",
               "cwd": self.ws}
        other = dict(own, workspace_id="w8", tab_id="w8:t5", pane_id="w8:p5",
                     cwd=str(Path(self.tmp, "other_ws", "src")))
        self.agents.extend([own, other])
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w7", HERDR_PANE_ID="p1"):
            self.assertEqual(self.check(), 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-coordinator @ w8 (w8:p5)", report)
        self.assertNotIn("(w9:p0)", report)

    def test_legacy_layout_accepts_live_coordinator_in_src(self):
        row = {"workspace_id": "w7", "tab_id": "t0", "pane_id": "p0",
               "cwd": str(Path(self.ws, "src"))}
        self.agents.append(dict(row, name="sf-coordinator"))
        self.panes.append(dict(row, label="sf-coordinator"))
        self.panes.append({"workspace_id": "w7", "tab_id": "t1", "pane_id": "p1", "label": "sf-i7-lead"})
        with patch.dict(os.environ, HERDR_PANE_ID="p1", HERDR_WORKSPACE_ID="w7"):
            self.assertEqual(self.check(), 0, self.err.getvalue())

    def test_legacy_layout_recognizes_calling_coordinator_after_cwd_change(self):
        own = {"workspace_id": "w7", "tab_id": "t0", "pane_id": "p0",
               "cwd": str(Path(self.ws, "src", "herdr-tracks"))}
        self.agents.append(dict(own, name="sf-coordinator"))
        self.panes.append(dict(own, label="sf-coordinator"))
        with patch.dict(os.environ, HERDR_PANE_ID="p0", HERDR_WORKSPACE_ID="w7"):
            self.assertEqual(self.check(), 0, self.err.getvalue())
            self.agents.append(dict(own, name="sf-coordinator", workspace_id="w8", pane_id="p5"))
            self.assertEqual(self.check(), 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-coordinator @ w8 (p5)", report)
        self.assertNotIn("(p0)", report)

    def test_legacy_layout_reports_only_other_workspace_coordinator(self):
        own = {"workspace_id": "w7", "tab_id": "t0", "pane_id": "p0", "cwd": str(Path(self.ws, "src"))}
        other = {"workspace_id": "w8", "tab_id": "t5", "pane_id": "p5",
                 "cwd": str(Path(self.tmp, "other_ws", "src"))}
        self.agents.extend([dict(own, name="sf-coordinator"), dict(other, name="sf-coordinator")])
        self.panes.append(dict(own, label="sf-coordinator"))
        with patch.dict(os.environ, HERDR_PANE_ID="p1", HERDR_WORKSPACE_ID="w7"):
            self.assertEqual(self.check(), 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-coordinator @ w8 (p5)", report)
        self.assertNotIn("(p0)", report)

    def test_legacy_layout_reports_second_coordinator_in_same_workspace(self):
        own = {"workspace_id": "w7", "tab_id": "t0", "pane_id": "p0",
               "cwd": str(Path(self.ws, "worktree", "7", "demo"))}
        other = {"workspace_id": "w7", "tab_id": "t9", "pane_id": "p9", "cwd": str(Path(self.ws, "src"))}
        for row in (own, other):
            self.agents.append(dict(row, name="sf-coordinator"))
            self.panes.append(dict(row, label="sf-coordinator"))
        with patch.dict(os.environ, HERDR_PANE_ID="p0", HERDR_WORKSPACE_ID="w7"):
            self.assertEqual(self.check(), 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-coordinator @ w7 (p9)", report)
        self.assertNotIn("(p0)", report)

    def assert_moved_builder_reported(self):
        rc = self.check()
        self.assertEqual(rc, 8, self.err.getvalue())
        report = self.err.getvalue().strip().splitlines()[-1]
        self.assertIn("sf-i7-builder", report)
        self.assertRegex(report, r"\b(w7|project)\b")

    def test_builder_agent_on_unregistered_tab_is_reported(self):
        self.agents.append({"name": "sf-i7-builder", "workspace_id": "w7", "tab_id": "t9", "pane_id": "p2"})
        self.assert_moved_builder_reported()

    def test_builder_label_on_unregistered_tab_is_reported(self):
        self.panes.append({"label": "sf-i7-builder", "workspace_id": "w7", "tab_id": "t9", "pane_id": "p2"})
        self.assert_moved_builder_reported()

    def test_builder_on_registered_position_passes(self):
        row = {"workspace_id": "w7", "tab_id": "t1", "pane_id": "p2"}
        self.agents.append(dict(row, name="sf-i7-builder"))
        self.panes.append(dict(row, label="sf-i7-builder"))
        self.assertEqual(self.check(), 0, self.err.getvalue())
