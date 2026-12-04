"""#80 資源收集與建議平行數：只用假資料（假的 run），不連任何真的主機。"""
import io
import json
import os
import tempfile
import unittest

import _paths  # noqa: F401
import resources  # noqa: E402

TARGET = "builder@build-box.example.invalid"
KEY = "~/.ssh/id_secret_key_path"
WIN_TARGET = "winuser@win-box.example.invalid"


def probe_out(cores=8, load=1.0, total_kb=16 * 1024 * 1024, avail_kb=12 * 1024 * 1024, disk_kb=100 * 1024 * 1024,
              gpus=(), docker=True):
    lines = [f"cpu_cores={cores}", f"load_1m={load}", f"mem_total_kb={total_kb}", f"mem_available_kb={avail_kb}",
             f"disk_free_kb={disk_kb}"]
    lines += [f"gpu={g}" for g in gpus]
    lines += [f"docker={1 if docker else 0}", "probe_ok=1"]
    return "\n".join(lines) + "\n"


class FakeRun:
    """依 argv 是否含某個 ssh_target 回傳預先設定的 (rc, stdout, stderr)；本機以 "local" 為鍵。"""

    def __init__(self, table):
        self.table, self.calls = table, []

    def __call__(self, argv, stdin, timeout):
        self.calls.append((argv, stdin, timeout))
        for key, res in self.table.items():
            if key != "local" and key in argv:
                return res
        return self.table["local"]


def cfg_with_hosts(*hosts, machine=None, res=None):
    cfg = {"resources": dict(res or {}, hosts=list(hosts))}
    if machine:
        cfg["machine"] = machine
    return cfg


class FormulaTest(unittest.TestCase):
    def test_min_of_cpu_and_memory_limits(self):
        m = {"cpu_cores": 16, "load_1m": 2.0, "mem_available_mb": 8192}
        self.assertEqual(resources.recommend(m, {"cores": 2, "mem_mb": 4096}), 2)   # 記憶體限制
        m = {"cpu_cores": 8, "load_1m": 3.5, "mem_available_mb": 65536}
        self.assertEqual(resources.recommend(m, {"cores": 2, "mem_mb": 4096}), 2)   # floor(4.5/2)=2

    def test_overloaded_host_recommends_zero_not_negative(self):
        m = {"cpu_cores": 4, "load_1m": 9.0, "mem_available_mb": 65536}
        self.assertEqual(resources.recommend(m, {"cores": 2, "mem_mb": 4096}), 0)
        m = {"cpu_cores": 4, "load_1m": 0.0, "mem_available_mb": 1000}
        self.assertEqual(resources.recommend(m, {"cores": 1, "mem_mb": 4096}), 0)

    def test_defaults_and_config_and_cli_override(self):
        self.assertEqual(resources.per_job_from_config({}), {"cores": 2, "mem_mb": 4096})
        cfg = {"resources": {"per_job_cores": 4, "per_job_mem_mb": 8192}}
        self.assertEqual(resources.per_job_from_config(cfg), {"cores": 4, "mem_mb": 8192})
        self.assertEqual(resources.per_job_from_config(cfg, cores=1, mem_mb=1024), {"cores": 1, "mem_mb": 1024})

    def test_bypass_non_positive_per_job_is_rejected(self):
        for bad in (0, -1, "2", True):
            with self.subTest(bad=bad), self.assertRaises(resources.ConfigError):
                resources.per_job_from_config({"resources": {"per_job_cores": bad}})


class ParseTest(unittest.TestCase):
    def test_full_probe_with_gpus(self):
        m = resources.parse_probe(probe_out(gpus=("NVIDIA RTX A4000", "NVIDIA RTX A4000")))
        self.assertEqual(m["cpu_cores"], 8)
        self.assertEqual(m["mem_total_mb"], 16384)
        self.assertEqual(m["mem_available_mb"], 12288)
        self.assertEqual(m["disk_free_mb"], 102400)
        self.assertEqual(m["gpu_count"], 2)
        self.assertEqual(m["gpu_models"], ["NVIDIA RTX A4000"] * 2)
        self.assertTrue(m["docker"])

    def test_no_gpu_no_docker(self):
        m = resources.parse_probe(probe_out(docker=False))
        self.assertEqual((m["gpu_count"], m["gpu_models"], m["docker"]), (0, [], False))

    def test_incomplete_or_foreign_output_is_none(self):
        self.assertIsNone(resources.parse_probe(""))
        self.assertIsNone(resources.parse_probe("'getconf' is not recognized as an internal or external command\n"))
        self.assertIsNone(resources.parse_probe("cpu_cores=\nmem_total_kb=\nprobe_ok=1\n"))


class HostsTest(unittest.TestCase):
    def test_local_always_first_then_machine_then_hosts(self):
        cfg = cfg_with_hosts({"name": "b1", "ssh_target": TARGET}, machine={"label": "Windows", "ssh_target": WIN_TARGET})
        self.assertEqual([h["name"] for h in resources.hosts_from_config(cfg)], ["local", "Windows", "b1"])
        self.assertEqual([h["name"] for h in resources.hosts_from_config({})], ["local"])

    def test_bypass_duplicate_or_incomplete_hosts_rejected(self):
        for hosts in ([{"name": "local", "ssh_target": TARGET}], [{"name": "a", "ssh_target": TARGET}] * 2,
                      [{"name": "a"}], [{"ssh_target": TARGET}]):
            with self.subTest(hosts=hosts), self.assertRaises(resources.ConfigError):
                resources.hosts_from_config(cfg_with_hosts(*hosts))


class CollectTest(unittest.TestCase):
    def _collect(self, table, cfg):
        run = FakeRun(table)
        return resources.collect(cfg, run=run), run

    def test_one_record_per_host_and_unreachable_does_not_stop_others(self):
        cfg = cfg_with_hosts({"name": "b1", "ssh_target": TARGET, "ssh_key": KEY},
                             {"name": "b2", "ssh_target": "other.example.invalid"})
        out, run = self._collect({"local": (0, probe_out(), ""), TARGET: (0, probe_out(cores=32, load=0.0,
                                  avail_kb=64 * 1024 * 1024), ""),
                                  "other.example.invalid": (255, "", "ssh: connect to host 203.0.113.7 port 22: Connection refused\n")},
                                 cfg)
        hosts = {h["name"]: h for h in out["hosts"]}
        self.assertEqual(list(hosts), ["local", "b1", "b2"])
        self.assertTrue(hosts["local"]["reachable"] and hosts["local"]["local"])
        self.assertEqual(hosts["local"]["recommended_parallel"], 3)   # min(floor(7/2)=3, floor(12288/4096)=3)
        self.assertEqual(hosts["b1"]["recommended_parallel"], 16)     # min(16, 16)
        self.assertFalse(hosts["b2"]["reachable"])
        self.assertEqual(hosts["b2"]["reason"], "refused")
        self.assertEqual(hosts["b2"]["recommended_parallel"], 0)
        self.assertIsNone(hosts["b2"]["cpu_cores"])
        for h in out["hosts"]:
            self.assertEqual(set(h), {"name", "local", "reachable", "reason", "cpu_cores", "load_1m", "mem_total_mb",
                                      "mem_available_mb", "disk_free_mb", "gpu_count", "gpu_models", "docker",
                                      "recommended_parallel"})
        argv = next(c[0] for c in run.calls if TARGET in c[0])
        self.assertIn("BatchMode=yes", argv)
        self.assertEqual(argv[argv.index("-i") + 1], KEY)
        self.assertEqual(out["per_job"], {"cores": 2, "mem_mb": 4096})

    def test_reason_codes(self):
        cases = {(None, ""): "timeout", (127, ""): "ssh_missing",
                 (255, "builder@build-box: Permission denied (publickey).\n"): "auth_failed",
                 (255, "ssh: Could not resolve hostname build-box: Name or service not known\n"): "dns",
                 (255, "ssh: connect to host 203.0.113.7 port 22: Connection timed out\n"): "timeout",
                 (255, "kex_exchange_identification: read: Connection reset by peer\n"): "unreachable",
                 (1, "'sh' is not recognized as an internal or external command\n"): "probe_failed"}
        for (rc, err), want in cases.items():
            with self.subTest(rc=rc, err=err):
                out, _ = self._collect({"local": (0, probe_out(), ""), TARGET: (rc, "", err)},
                                       cfg_with_hosts({"name": "b1", "ssh_target": TARGET}))
                self.assertEqual(out["hosts"][1]["reason"], want)

    def test_windows_machine_output_is_probe_failed(self):
        out, _ = self._collect({"local": (0, probe_out(), ""), WIN_TARGET: (0, "Microsoft Windows [Version 10]\n", "")},
                               {"machine": {"label": "Windows", "ssh_target": WIN_TARGET}})
        h = out["hosts"][1]
        self.assertEqual((h["name"], h["reachable"], h["reason"], h["recommended_parallel"]),
                         ("Windows", False, "probe_failed", 0))

    def test_remote_without_docker_recommends_zero_local_does_not(self):
        out, _ = self._collect({"local": (0, probe_out(docker=False), ""), TARGET: (0, probe_out(docker=False), "")},
                               cfg_with_hosts({"name": "b1", "ssh_target": TARGET}))
        local, b1 = out["hosts"]
        self.assertGreater(local["recommended_parallel"], 0)
        self.assertTrue(b1["reachable"])
        self.assertEqual((b1["reason"], b1["recommended_parallel"]), ("no_docker", 0))

    def test_local_only_skips_remote(self):
        out, run = self._collect({"local": (0, probe_out(), ""), TARGET: (0, probe_out(), "")},
                                 cfg_with_hosts({"name": "b1", "ssh_target": TARGET}))
        self.assertEqual(len(out["hosts"]), 2)
        run = FakeRun({"local": (0, probe_out(), "")})
        out = resources.collect(cfg_with_hosts({"name": "b1", "ssh_target": TARGET}), run=run, local_only=True)
        self.assertEqual([h["name"] for h in out["hosts"]], ["local"])
        self.assertEqual(len(run.calls), 1)

    def test_bypass_connection_details_never_in_output(self):
        """隱私（強制）：ssh 錯誤訊息裡的 host、帳號、IP、金鑰路徑都不得出現在輸出中。"""
        err = f"Warning: Identity file {KEY} not accessible.\n{TARGET}: Permission denied (publickey).\n" \
              "ssh: connect to host 203.0.113.7 port 22: Connection refused\n"
        cfg = cfg_with_hosts({"name": "b1", "ssh_target": TARGET, "ssh_key": KEY},
                             machine={"label": "Windows", "ssh_target": WIN_TARGET, "ssh_key": KEY})
        for rc in (255, 1, None):
            with self.subTest(rc=rc):
                run = FakeRun({"local": (0, probe_out(), ""), TARGET: (rc, err, err), WIN_TARGET: (rc, err, err)})
                text = json.dumps(resources.collect(cfg, run=run))
                for secret in (TARGET, WIN_TARGET, "build-box", "builder", "winuser", "203.0.113.7", KEY, "id_secret"):
                    self.assertNotIn(secret, text)


class CliTest(unittest.TestCase):
    def _cfg(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        p = os.path.join(d, "config.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_exit_zero_with_unreachable_host_and_valid_json(self):
        p = self._cfg(f'[resources]\nper_job_cores = 1\n[[resources.hosts]]\nname = "b1"\nssh_target = "{TARGET}"\n')
        buf = io.StringIO()
        rc = resources.main(["--config", p], run=FakeRun({"local": (0, probe_out(), ""), TARGET: (None, "", "")}),
                            stdout=buf)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual([h["reachable"] for h in out["hosts"]], [True, False])
        self.assertEqual(out["per_job"]["cores"], 1)
        self.assertNotIn(TARGET, buf.getvalue())

    def test_cli_flag_overrides_config(self):
        p = self._cfg("[resources]\nper_job_mem_mb = 1024\n")
        buf = io.StringIO()
        resources.main(["--config", p, "--per-job-mem-mb", "6144"], run=FakeRun({"local": (0, probe_out(), "")}),
                       stdout=buf)
        self.assertEqual(json.loads(buf.getvalue())["per_job"]["mem_mb"], 6144)

    def test_bad_config_exits_2(self):
        p = self._cfg('[[resources.hosts]]\nname = "local"\nssh_target = "x"\n')
        self.assertEqual(resources.main(["--config", p], run=FakeRun({"local": (0, probe_out(), "")}),
                                        stdout=io.StringIO()), 2)

    def test_probe_script_is_read_only(self):
        """探測腳本不得寫入主機（不汙染）：沒有重導向寫檔、沒有 sudo、安裝或修改設定的指令。"""
        for bad in (">>", "> ~", "sudo", "apt", "pip ", "rm ", "mkdir", "docker run", "docker rm", "prune", "tee "):
            self.assertNotIn(bad, resources.PROBE)


def host_rec(name, reachable=True, cores=8, load=1.0, total=16384, avail=12000, reason=None):
    return {"name": name, "reachable": reachable, "reason": reason, "cpu_cores": cores if reachable else None,
            "load_1m": load if reachable else None, "mem_total_mb": total if reachable else None,
            "mem_available_mb": avail if reachable else None}


TH = {"load_ratio": 1.0, "mem_available_ratio": 0.10}


class TransitionTest(unittest.TestCase):
    def test_states(self):
        self.assertEqual(resources.host_state(host_rec("a"), TH), "ok")
        self.assertEqual(resources.host_state(host_rec("a", reachable=False), TH), "unreachable")
        self.assertEqual(resources.host_state(host_rec("a", load=8.5), TH), "overloaded")
        self.assertEqual(resources.host_state(host_rec("a", avail=1000), TH), "overloaded")

    def test_thresholds_defaults_and_config(self):
        self.assertEqual(resources.thresholds_from_config({}), TH)
        cfg = {"resources": {"overload_load_ratio": 2.0, "overload_mem_available_ratio": 0.2}}
        self.assertEqual(resources.thresholds_from_config(cfg), {"load_ratio": 2.0, "mem_available_ratio": 0.2})

    def test_bypass_repeated_samples_do_not_renotify(self):
        states, all_events = {}, []
        seq = [[host_rec("a"), host_rec("b", reachable=False, reason="timeout")],
               [host_rec("a"), host_rec("b", reachable=False, reason="timeout")],
               [host_rec("a", load=20), host_rec("b", reachable=False, reason="refused")],
               [host_rec("a", load=20), host_rec("b")],
               [host_rec("a", load=20), host_rec("b")],
               [host_rec("a"), host_rec("b")]]
        for hosts in seq:
            states, ev = resources.transitions(states, {"hosts": hosts}, TH)
            all_events.append([(e["host"], e["event"]) for e in ev])
        self.assertEqual(all_events, [[("b", "unreachable")], [], [("a", "overloaded")], [("b", "recovered")], [],
                                      [("a", "recovered")]])
        self.assertEqual(states, {"a": "ok", "b": "ok"})

    def test_overloaded_to_unreachable_reports_once(self):
        s, ev = resources.transitions({"a": "overloaded"}, {"hosts": [host_rec("a", reachable=False)]}, TH)
        self.assertEqual([(e["event"], e["from"]) for e in ev], [("unreachable", "overloaded")])


class WatchTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        self.out = os.path.join(d, "ws", ".box", "resources.jsonl")

    def test_appends_samples_and_notifies_per_transition(self):
        samples = iter([{"hosts": [host_rec("a")]}, {"hosts": [host_rec("a", reachable=False, reason="timeout")]},
                        {"hosts": [host_rec("a", reachable=False, reason="timeout")]}, {"hosts": [host_rec("a")]}])
        got, slept = [], []
        resources.watch({}, self.out, interval=5, notify=got.append, sleep=slept.append, count=4,
                        collect_fn=lambda: next(samples), clock=lambda: 1.0)
        self.assertEqual([e["event"] for e in got], ["unreachable", "recovered"])
        self.assertEqual(slept, [5, 5, 5])
        lines = [json.loads(x) for x in open(self.out, encoding="utf-8")]
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[1]["events"][0]["event"], "unreachable")
        self.assertEqual(lines[2]["events"], [])
        self.assertEqual(lines[0]["ts"], 1.0)

    def test_bypass_failing_host_or_sample_does_not_stop_loop(self):
        def run(argv, stdin, timeout):
            if TARGET in argv:
                raise RuntimeError("boom")
            return 0, probe_out(), ""
        cfg = cfg_with_hosts({"name": "b1", "ssh_target": TARGET})
        got = []
        resources.watch(cfg, self.out, notify=got.append, run=run, sleep=lambda s: None, count=2)
        lines = [json.loads(x) for x in open(self.out, encoding="utf-8")]
        self.assertEqual(len(lines), 2)
        self.assertEqual([h["reason"] for h in lines[0]["hosts"]], [None, "probe_error"])
        self.assertEqual([e["host"] for e in got], ["b1"])

        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("x")
            return {"hosts": [host_rec("a")]}

        def bad_notify(e):
            raise RuntimeError("notifier down")
        out2 = self.out + "2"
        resources.watch({}, out2, notify=bad_notify, sleep=lambda s: None, count=3, collect_fn=flaky)
        lines = [json.loads(x) for x in open(out2, encoding="utf-8")]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[1]["error"], "OSError")

    def test_cli_watch_writes_ws_box_jsonl(self):
        d = os.path.dirname(os.path.dirname(self.out))
        p = os.path.join(os.path.dirname(d), "config.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("")
        rc = resources.main(["--config", p, "--watch", "--ws", d, "--count", "1", "--interval", "0"],
                            run=FakeRun({"local": (0, probe_out(), "")}))
        self.assertEqual(rc, 0)
        self.assertEqual(len(open(self.out, encoding="utf-8").readlines()), 1)
        self.assertEqual(resources.main(["--config", p, "--watch"], run=FakeRun({"local": (0, probe_out(), "")})), 2)


class DocTest(unittest.TestCase):
    def test_skill_and_example_document_resources(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        skill = open(os.path.join(root, "skills/tdd-workflow/SKILL.md"), encoding="utf-8").read()
        self.assertIn("use/resources.py", skill)
        example = open(os.path.join(root, "config.example.toml"), encoding="utf-8").read()
        self.assertIn("[resources]", example)
        self.assertIn("per_job_mem_mb", example)
        gi = open(os.path.join(root, "..", ".gitignore"), encoding="utf-8").read()
        self.assertIn("herdr-tracks/config.toml", gi)


if __name__ == "__main__":
    unittest.main()
