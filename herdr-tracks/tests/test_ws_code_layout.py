import json
from pathlib import Path

from init_helpers import WsCase
from fake_herdr import FakeHerdr
from test_ws_code_names import configure_code
import team_layout


class LabelLayout(WsCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.box = str(Path(self.ws, ".box"))
        self.herdr = FakeHerdr()
        self.labels = {}

    def run_herdr(self, args):
        if args[:2] == ["pane", "rename"]:
            self.labels[args[2]] = args[3]
            return 0, json.dumps({"result": {}})
        rc, out = self.herdr(args)
        if args[:2] == ["pane", "list"]:
            data = json.loads(out)
            for row in data["result"]["panes"]:
                row["label"] = self.labels.get(row["pane_id"], "")
            out = json.dumps(data)
        return rc, out

    def ensure(self, role):
        return team_layout.ensure_slot("i680", role, self.box, run=self.run_herdr)["pane_id"]

    def test_restore_missing_agent_name_in_recorded_slot(self):
        def run(args):
            if args[:2] == ["agent", "rename"]:
                self.assertEqual(args[2], agent["pane_id"])
                agent["name"] = args[3]
                return 0, json.dumps({"result": {}})
            return self.run_herdr(args)

        roles = ("lead", "builder", "tester", "reviewer-spec")
        slots = {role: self.ensure(role) for role in roles}
        for role, pane in slots.items():
            with self.subTest(role=role):
                expected = self.labels[pane]
                self.herdr.add_agent(None if role == "lead" else "", pane)
                agent = self.herdr.agents[-1]
                try:
                    result = team_layout.ensure_slot("i680", role, self.box, run=run)
                except team_layout.TeamLayoutError as exc:
                    self.fail(f"{expected} 標籤與位置相符仍遭拒絕：{exc}")
                finally:
                    self.herdr.agents.remove(agent)
                self.assertEqual(result["pane_id"], pane)
                self.assertEqual(agent["name"], expected)

    def test_restore_round_name_from_matching_label(self):
        def run(args):
            if args[:2] == ["agent", "rename"]:
                self.assertEqual(args[2], agent["pane_id"])
                agent["name"] = args[3]
                return 0, json.dumps({"result": {}})
            return self.run_herdr(args)

        self.ensure("lead")
        for role, name in (("tester", "sf-i680-tester-r2"),
                           ("reviewer-spec", "sf-i680-review-spec-r2")):
            with self.subTest(role=role):
                pane = self.ensure(role)
                self.labels[pane] = name
                self.herdr.add_agent("", pane)
                agent = self.herdr.agents[-1]
                try:
                    result = team_layout.ensure_slot("i680", role, self.box, run=run, agent_name=name)
                except team_layout.TeamLayoutError as exc:
                    self.fail(f"{name} 標籤與位置相符仍遭拒絕：{exc}")
                finally:
                    self.herdr.agents.remove(agent)
                self.assertEqual(result["pane_id"], pane)
                self.assertEqual(agent["name"], name)
                self.assertEqual(self.labels[pane], name)

    def test_reject_unidentified_occupant_and_report_label(self):
        roles = ("lead", "builder", "tester", "reviewer-spec")
        slots = {role: self.ensure(role) for role in roles}
        for role, pane in slots.items():
            expected = self.labels[pane]
            for name, label in ((None, expected.replace("i680", "i681")),
                                ("", expected + "-other")):
                with self.subTest(role=role, label=label):
                    self.labels[pane] = label
                    self.herdr.add_agent(name, pane)
                    try:
                        with self.assertRaises(team_layout.TeamLayoutError) as caught:
                            self.ensure(role)
                        self.assertIn(label, str(caught.exception))
                        self.assertEqual(self.labels[pane], label)
                    finally:
                        self.herdr.agents.pop()
                        self.labels[pane] = expected

    def test_reject_unnamed_agent_labelled_for_another_slot(self):
        roles = ("lead", "builder", "tester", "reviewer-spec")
        slots = {role: self.ensure(role) for role in roles}
        for role, pane in slots.items():
            with self.subTest(role=role):
                original = self.labels[pane]
                self.labels[pane] = "sf-i680-review-final"
                self.herdr.add_agent("", pane)
                try:
                    with self.assertRaises(team_layout.TeamLayoutError) as caught:
                        self.ensure(role)
                    self.assertIn("sf-i680-review-final", str(caught.exception))
                    self.assertEqual(self.labels[pane], "sf-i680-review-final")
                finally:
                    self.herdr.agents.pop()
                    self.labels[pane] = original

    def test_foreign_agent_overrides_matching_label_and_reports_it(self):
        roles = ("lead", "builder", "tester", "reviewer-spec")
        slots = {role: self.ensure(role) for role in roles}
        for role, pane in slots.items():
            label = self.labels[pane]
            for name in (label.replace("i680", "i681"), label.replace("sf-", "ws-")):
                with self.subTest(role=role, name=name):
                    self.herdr.add_agent(name, pane)
                    try:
                        with self.assertRaises(team_layout.TeamLayoutError) as caught:
                            self.ensure(role)
                        self.assertIn(label, str(caught.exception))
                    finally:
                        self.herdr.agents.pop()

    def test_created_panes_get_role_labels(self):
        lead = self.ensure("lead")
        builder = self.ensure("builder")
        self.assertEqual(self.labels, {lead: "sf-i680-lead", builder: "sf-i680-builder"})

    def test_recorded_tab_wins_over_earlier_similarly_named_agent(self):
        _, outside = self.herdr.add_tab("i680")
        lead = self.ensure("lead")
        self.herdr.add_agent("sf-i680-lead", outside)
        self.labels[lead] = "changed"
        try:
            selected = self.ensure("lead")
        except team_layout.TeamLayoutError as exc:
            self.fail(f"位置表已記錄仍存在的 lead：{exc}")
        self.assertEqual(selected, lead)
        self.assertEqual(self.labels, {lead: "sf-i680-lead"})

    def test_ensure_and_rebalance_repair_renamed_pane(self):
        self.ensure("lead")
        pane = self.ensure("builder")
        self.herdr.add_agent("sf-i680-builder", pane)
        for action in ("ensure", "rebalance"):
            with self.subTest(action=action):
                self.labels[pane] = "changed"
                if action == "ensure":
                    self.ensure("builder")
                else:
                    team_layout.rebalance("i680", self.box, run=self.run_herdr)
                self.assertEqual(self.labels[pane], "sf-i680-builder")
