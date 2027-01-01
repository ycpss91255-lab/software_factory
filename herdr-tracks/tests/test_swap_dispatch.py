import importlib
import json
import subprocess
from unittest.mock import patch

import _paths
import coordinator
import resources
from init_helpers import fake_gh_login
from test_coordinator_cli import Env, cli
from test_expand import FakeGh, issue
from test_lead import FakeHerdr
from test_resources import probe_out


def host_probe(available, psi, free, total=8192, memory=32054):
    probe = probe_out(total_kb=memory * 1024, avail_kb=available * 1024)
    probe = probe.replace("swap_total_kb=0", f"swap_total_kb={total * 1024}")
    probe = probe.replace("swap_free_kb=0", "" if free is None else f"swap_free_kb={free * 1024}")
    return probe if psi is None else probe + f"psi_memory_some_avg10={psi}\n"


def setUpModule():
    fake_gh_login()


class SwapDispatchTest(Env):
    def test_watch_rejects_invalid_swap_threshold_before_sampling(self):
        import io
        from contextlib import redirect_stderr
        from pathlib import Path
        from test_resources import FakeRun

        with open(self.cfg, "a", encoding="utf-8") as config:
            config.write("[resources]\nswap_free_low_mb=-1\n")
        log = Path(self.cfg).with_name("watch.jsonl")
        err = io.StringIO()
        with redirect_stderr(err):
            rc = resources.main(["--config", self.cfg, "--local-only", "--watch",
                                 "--count", "1", "--out", str(log)],
                                run=FakeRun({"local": (0, host_probe(15220, 0, 77), "")}))
        samples = log.read_text(encoding="utf-8") if log.exists() else ""
        self.assertEqual(rc, 2, samples or err.getvalue())
        self.assertIn("swap_free_low_mb", err.getvalue())
        self.assertEqual(samples, "")

    def test_resource_cli_explains_low_swap_decision(self):
        import io
        from test_resources import FakeRun

        for available, psi, decision in ((15220, 0, "warn|警告|警示"),
                                         (1024, 0, "block|deny|overload|阻擋|擋下|拒絕"),
                                         (15220, 25, "block|deny|overload|阻擋|擋下|拒絕")):
            with self.subTest(available=available, psi=psi):
                probe = host_probe(available, psi, 77)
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
        import os
        import shlex

        box = self.tmp + "/p_ws/.box"
        os.makedirs(box, exist_ok=True)
        table = coordinator.StatusTable()
        agents, tabs = [], []
        for issue in (81, 83):
            table.dispatched(issue, 1, config=self.cfg, box=box)
            table.rows[issue]["lead_command"] = f"python3 -I lead_run.py --issue {issue} --slug demo"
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

    def dispatch_sample(self, available=15220, psi=0.0, free=77, total=8192, memory=32054, **kwargs):
        rc, output, calls = self.dispatch_target(["--issue", "7", "--slug", "demo"],
                                                 host_probe(available, psi, free, total, memory), **kwargs)
        if rc:
            self.assertFalse(any(call[:2] in (("tab", "create"), ("pane", "run")) for call in calls))
        else:
            self.assertTrue(any(call[:2] == ("pane", "run") and "lead_run.py" in call[-1] for call in calls))
        return rc, output

    def dispatch_queue(self, available=15220, psi=0.0, free=77, **kwargs):
        rc, output, calls = self.dispatch_target(["--issues", "7:demo"], host_probe(available, psi, free),
                                                 gh=FakeGh({7: issue(7)}), **kwargs)
        launched = any(call[:2] == ("pane", "run") and "lead_run.py" in call[-1] for call in calls)
        return rc, output, launched

    def team_run(self, *statuses):
        table = coordinator.StatusTable()
        table.dispatched(81, 1, config=self.cfg, box=self.tmp + "/p_ws/.box")
        table.blocked(81, 2)
        table.save(self.state)
        agents = [dict(name=f"i81-claude-{role}", agent_status=status, tab_id="w1:t81", pane_id=f"w1:t81:{role}")
                  for role, status in zip(("lead", "builder"), statuses)]
        tabs = [dict(tab_id="w1:t81", label="i81")]
        return lambda argv: (0, json.dumps({"result": {"agents": agents, "tabs": tabs}}))

    def dispatch_target(self, target, probe, **kwargs):
        herdr = FakeHerdr()
        run = subprocess.run

        def command(argv, **options):
            if argv == ["sh", "-s"]:
                return subprocess.CompletedProcess(argv, 0, probe, "")
            if argv[0] == "herdr":
                args = argv[3:] if argv[1] == "--machine" else argv[1:]
                return subprocess.CompletedProcess(argv, 0, json.dumps(herdr(*args)), "")
            return run(argv, **options)

        with patch.dict(vars(resources)), patch("subprocess.run", side_effect=command):
            importlib.reload(resources)
            rc, output = cli(["dispatch", "--config", self.cfg, *target,
                              "--ws", self.tmp + "/p_ws", "--cwd", self.tmp, "--state", self.state], **kwargs)
        return rc, output, herdr.calls

    def test_queue_dispatch_warns_but_launches_with_spare_memory(self):
        rc, output, launched = self.dispatch_queue()
        self.assertEqual(rc, 0, output)
        self.assertTrue(launched, output)
        self.assertRegex(output, r"(?i)warn|警告|警示")
        self.assertIn("77", output)

    def test_queue_dispatch_blocked_by_memory_suggests_pause(self):
        _, output, launched = self.dispatch_queue(available=1024, run=self.team_run("idle"))
        self.assertFalse(launched, output)
        self.assertIn("coordinator.py pause", output)
        self.assertIn("--issue 81", output)

    def test_queue_dispatch_stops_on_invalid_swap_threshold(self):
        with open(self.cfg, "a", encoding="utf-8") as config:
            config.write("[resources]\nswap_free_low_mb=-1\n")
        rc, output, launched = self.dispatch_queue()
        self.assertFalse(launched, output)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("swap_free_low_mb", output)

    def test_blocked_dispatch_suggests_pause_for_finished_team(self):
        for statuses, listed in ((("done", "done"), True), (("idle", "done"), True), (("done", "working"), False)):
            with self.subTest(statuses=statuses):
                rc, output = self.dispatch_sample(available=1024, run=self.team_run(*statuses))
                self.assertNotEqual(rc, 0, output)
                self.assertEqual("--issue 81" in output, listed, output)

    def test_dispatch_still_blocks_when_only_pressure_is_unreadable(self):
        rc, output = self.dispatch_sample(psi=None)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("blocked", output)
        self.assertRegex(output, r"(?i)swap|交換空間")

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
        rc, output = self.dispatch_sample(available=0, psi=None, free=623, total=4096, memory=0)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("623", output)
        self.assertIn("937", output)
        row = coordinator.StatusTable.load(self.state).rows.get(7, {})
        self.assertNotEqual(row.get("state"), "進行中")
