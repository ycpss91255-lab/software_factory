from unittest.mock import patch

import _paths
import coordinator
from init_helpers import fake_gh_login
from test_coordinator_cli import Env, cli
from test_swap_admission import sample


def setUpModule():
    fake_gh_login()


class SwapDispatchTest(Env):
    def test_resource_cli_explains_low_swap_decision(self):
        import io
        import json

        import resources
        from test_resources import FakeRun, probe_out

        for available, psi, decision in ((15220, 0, "warn|警告|警示"),
                                         (1024, 0, "block|deny|overload|阻擋|擋下|拒絕"),
                                         (15220, 25, "block|deny|overload|阻擋|擋下|拒絕")):
            with self.subTest(available=available, psi=psi):
                probe = probe_out(total_kb=32054 * 1024, avail_kb=available * 1024)
                probe = probe.replace("swap_total_kb=0", f"swap_total_kb={8192 * 1024}")
                probe = probe.replace("swap_free_kb=0", f"swap_free_kb={77 * 1024}")
                probe += f"psi_memory_some_avg10={psi}\n"
                out = io.StringIO()
                rc = resources.main(["--config", self.cfg, "--local-only"],
                                    run=FakeRun({"local": (0, probe, "")}), stdout=out)
                self.assertEqual(rc, 0)
                host = json.loads(out.getvalue())["hosts"][0]
                self.assertEqual(host["swap_free_mb"], 77)
                self.assertEqual(host["psi_mem_some_avg10"], psi)
                details = json.dumps({k: v for k, v in host.items()
                                      if v and k not in ("swap_free_mb", "swap_total_mb")}, ensure_ascii=False)
                self.assertRegex(details, "(?i)" + decision)
                self.assertRegex(details, r"(?i)swap|交換空間")
                if decision.startswith("warn"):
                    self.assertNotRegex(details, "(?i)block|deny|overload|阻擋|擋下|拒絕")


    def test_blocked_dispatch_suggests_pause_for_idle_team_only(self):
        import json

        table = coordinator.StatusTable()
        agents, tabs = [], []
        for issue, status in ((81, "idle"), (82, "working")):
            table.dispatched(issue, 1, config=self.cfg, box=self.tmp + "/p_ws/.box")
            table.blocked(issue, 2)
            tab = f"w1:t{issue}"
            tabs.append(dict(tab_id=tab, label=f"i{issue}"))
            agents.append(dict(name=f"i{issue}-claude-lead", agent_status=status,
                               tab_id=tab, pane_id=f"{tab}:p1"))
        table.save(self.state)

        def run(argv):
            return 0, json.dumps({"result": {"agents": agents, "tabs": tabs}})

        rc, output = self.dispatch_sample(available=1024, run=run)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("coordinator.py pause", output)
        self.assertIn("--issue 81", output)
        self.assertNotIn("--issue 82", output)
        self.assertIn("--state", output)
        self.assertIn(self.state, output)
        self.assertIn("--reason", output)


    def test_suggested_pause_runs_and_skips_team_with_running_lead(self):
        import fcntl
        import json
        import os
        import shlex

        box = self.tmp + "/p_ws/.box"
        os.makedirs(box, exist_ok=True)
        table = coordinator.StatusTable()
        agents, tabs = [], []
        for issue in (81, 83):
            table.dispatched(issue, 1, config=self.cfg, box=box)
            tab = f"w1:t{issue}"
            tabs.append(dict(tab_id=tab, label=f"i{issue}"))
            agents.append(dict(name=f"i{issue}-claude-lead", agent_status="idle",
                               tab_id=tab, pane_id=f"{tab}:p1"))
        table.save(self.state)

        def run(argv):
            return 0, json.dumps({"result": {"agents": agents, "tabs": tabs}})

        with open(f"{box}/lead-83.lock", "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rc, output = self.dispatch_sample(available=1024, run=run)
        self.assertNotEqual(rc, 0, output)
        self.assertNotIn("--issue 83", output)

        def texts(value):
            if isinstance(value, dict):
                value = list(value.values())
            if isinstance(value, list):
                return [text for item in value for text in texts(item)]
            return [value] if isinstance(value, str) else []

        lines = []
        for line in output.splitlines():
            try:
                lines += [part for text in texts(json.loads(line)) for part in text.splitlines()]
            except ValueError:
                lines.append(line)
        commands = [line.partition("coordinator.py pause")[2].partition("`")[0]
                    for line in lines if "coordinator.py pause" in line]
        self.assertEqual(len(commands), 1, output)
        rc, detail = cli(["pause", *shlex.split(commands[0])], run=lambda argv: (1, ""))
        self.assertEqual(rc, 0, detail)
        rc, detail = cli(["pauses", "--state", self.state])
        self.assertEqual([row.get("issue") for row in json.loads(detail)], [81], detail)

    def dispatch_sample(self, available=15220, psi=0.0, free=77, **kwargs):
        host = dict(sample(8192, free), mem_total_mb=32054, mem_available_mb=available,
                    mem_available_pct=round(available * 100 / 32054, 1), psi_mem_some_avg10=psi)
        with patch("resources.local_sample", return_value=host), \
                patch("lead.launch", return_value="i7-claude-lead"):
            rc, output = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                              "--ws", self.tmp + "/p_ws", "--cwd", self.tmp, "--state", self.state], **kwargs)
        return rc, output

    def test_dispatch_warns_but_launches_with_spare_memory(self):
        rc, output = self.dispatch_sample()
        self.assertEqual(rc, 0, output)
        self.assertIn("i7-claude-lead", output)
        self.assertRegex(output, r"(?i)warn|警告|警示")
        self.assertRegex(output, r"(?i)swap|交換空間")

    def test_dispatch_with_ample_swap_has_no_warning(self):
        rc, output = self.dispatch_sample(free=8000)
        self.assertEqual(rc, 0, output)
        self.assertIn("i7-claude-lead", output)
        self.assertNotRegex(output, r"(?i)warn|警告|警示|swap|交換空間")

    def test_dispatch_still_blocks_low_memory_pressure_or_unknown_swap(self):
        for values in (dict(available=1024), dict(psi=25.0), dict(free=None)):
            with self.subTest(values=values):
                rc, output = self.dispatch_sample(**values)
                self.assertNotEqual(rc, 0, output)
                self.assertIn("blocked", output)
                self.assertRegex(output, r"(?i)swap|交換空間")


    def test_dispatch_blocks_low_swap_before_launch(self):
        with open(self.cfg, "a", encoding="utf-8") as config:
            config.write("[resources]\nswap_free_low_mb=937\n")
        with patch("resources.local_sample", return_value=sample(4096, 623)), \
                patch("lead.launch", return_value="i7-claude-lead") as launch:
            rc, output = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                              "--ws", self.tmp + "/p_ws", "--cwd", self.tmp, "--state", self.state])
        self.assertNotEqual(rc, 0, output)
        launch.assert_not_called()
        self.assertIn("623", output)
        self.assertIn("937", output)
        row = coordinator.StatusTable.load(self.state).rows.get(7, {})
        self.assertNotEqual(row.get("state"), "進行中")
