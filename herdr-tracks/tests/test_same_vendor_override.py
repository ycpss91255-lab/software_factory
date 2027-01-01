import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import preflight  # noqa: E402
import role_chain  # noqa: E402
import roles  # noqa: E402
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402

REASON = "token 不足，本週 builder 與最後把關都用 codex"
TABLE = {"coding": "codex", "final_review": "codex"}


def write_record(ws, value, key="allow_same_vendor"):
    d = os.path.join(ws, ".herdr-tracks", "settings")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "allow_same_vendor.json"), "w", encoding="utf-8") as f:
        json.dump({"key": key, "value": value}, f, ensure_ascii=False)


def record(ws, table=None, waive=("final_review≠coding",), reason=REASON):
    table = TABLE if table is None else table
    value = {"reason": reason, "waive": sorted(waive), "roles": role_chain.roles_fingerprint(table)}
    write_record(ws, json.dumps(value, ensure_ascii=False, sort_keys=True))


def same(**extra):
    return {"roles": {**TABLE, **extra}}


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class WsCase(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.ws, True)


class OverrideReadTest(WsCase):
    def test_record_naming_the_current_violation_takes_effect(self):
        record(self.ws)
        self.assertEqual(roles.same_vendor_override(same(), self.ws), REASON)

    def test_config_flag_never_enables_it(self):
        with self.assertRaises(ValueError) as cm:
            roles.same_vendor_override(same(allow_same_vendor=True), self.ws)
        self.assertIn("allow_same_vendor", str(cm.exception))
        self.assertIn("init", str(cm.exception))

    def test_agent_re_adding_the_flag_is_refused_even_with_a_record(self):
        record(self.ws)
        for flag in (True, False, "yes"):
            with self.subTest(flag=flag):
                with self.assertRaises(ValueError):
                    roles.same_vendor_override(same(allow_same_vendor=flag), self.ws)
                with self.assertRaises(ValueError):
                    roles.load_roles(same(allow_same_vendor=flag))

    def test_record_covering_a_different_violation_is_refused(self):
        record(self.ws, waive=("coding≠review",))
        with self.assertRaises(ValueError) as cm:
            roles.same_vendor_override(same(), self.ws)
        self.assertIn("final_review≠coding", str(cm.exception))

    def test_record_must_cover_every_current_violation(self):
        record(self.ws, table={**TABLE, "test_writers": ["codex"]})
        with self.assertRaises(ValueError):
            roles.same_vendor_override(same(test_writers=["codex"]), self.ws)

    def test_record_for_a_different_config_is_refused(self):
        record(self.ws, table={**TABLE, "research": "claude"})
        with self.assertRaises(ValueError) as cm:
            roles.same_vendor_override(same(), self.ws)
        self.assertIn("init", str(cm.exception))

    def test_no_record_or_no_ws_means_no_override(self):
        self.assertIsNone(roles.same_vendor_override(same(), self.ws))
        record(self.ws)
        self.assertIsNone(roles.same_vendor_override(same(), None))

    def test_record_is_ignored_when_nothing_is_violated(self):
        record(self.ws)
        self.assertIsNone(roles.same_vendor_override({"roles": {"coding": "codex"}}, self.ws))

    def test_bad_record_is_refused(self):
        fp = role_chain.roles_fingerprint(TABLE)
        bad_values = (
            "", REASON, "{not json", json.dumps([1]),
            json.dumps({"reason": "", "waive": ["final_review≠coding"], "roles": fp}),
            json.dumps({"reason": "y", "waive": ["final_review≠coding"], "roles": fp}),
            json.dumps({"reason": REASON, "waive": [], "roles": fp}),
            json.dumps({"reason": REASON, "waive": "final_review≠coding", "roles": fp}),
            json.dumps({"reason": REASON, "waive": ["final_review≠coding"]}),
        )
        for value in bad_values:
            with self.subTest(value=value):
                write_record(self.ws, value)
                with self.assertRaises(ValueError):
                    roles.same_vendor_override(same(), self.ws)
        record(self.ws)
        with open(os.path.join(self.ws, ".herdr-tracks", "settings", "allow_same_vendor.json"), encoding="utf-8") as f:
            good = json.load(f)["value"]
        write_record(self.ws, good, key="other")
        with self.assertRaises(ValueError):
            roles.same_vendor_override(same(), self.ws)


class OverrideResolveTest(WsCase):
    def test_resolve_all_keeps_violations_and_adds_warnings(self):
        record(self.ws, table={**TABLE, "review": "codex"}, waive=("coding≠review", "final_review≠coding"))
        out = roles.resolve_all(same(review="codex"), self.ws)
        self.assertEqual(out["same_vendor_override"], REASON)
        self.assertEqual(out["chain_vendor_violations"], [["final_review", "coding", "openai"]])
        self.assertNotIn("vendor_violations", out)
        self.assertEqual(len(out["vendor_warnings"]), 1)
        self.assertTrue(all(REASON in w for w in out["vendor_warnings"]))

    def test_resolve_all_without_override_has_no_warnings(self):
        out = roles.resolve_all({"roles": {"final_review": "codex"}}, self.ws)
        self.assertIsNone(out["same_vendor_override"])
        self.assertEqual(out["vendor_warnings"], [])

    def test_resolve_all_refuses_the_config_flag(self):
        record(self.ws)
        with self.assertRaises(ValueError):
            roles.resolve_all(same(allow_same_vendor=True), self.ws)

    def write_cfg(self, body):
        p = os.path.join(self.ws, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        return p

    def test_main_with_ws_passes_under_override(self):
        record(self.ws)
        p = self.write_cfg('[roles]\ncoding = "codex"\nfinal_review = "codex"\n')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(roles.main([p, "--ws", self.ws]), 0)
            self.assertEqual(roles.main([p]), 1)

    def test_main_with_config_flag_is_a_config_error(self):
        record(self.ws)
        p = self.write_cfg('[roles]\ncoding = "codex"\nfinal_review = "codex"\nallow_same_vendor = true\n')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(roles.main([p, "--ws", self.ws]), 2)


def rows(fn, cfg, ws):
    out = []
    fn(lambda ok, name, detail="", fix="": out.append((ok, name, detail, fix)), cfg, ws)
    return out


class OverridePreflightTest(WsCase):
    def test_override_turns_failures_into_warnings(self):
        record(self.ws, table={**TABLE, "review": "codex"}, waive=("coding≠review", "final_review≠coding"))
        for fn in (preflight.check_chain,):
            with self.subTest(fn=fn.__name__):
                r = rows(fn, same(review="codex"), self.ws)
                self.assertTrue(all(x[0] for x in r), r)
                warned = [x for x in r if "⚠" in x[2]]
                self.assertTrue(warned, r)
                self.assertTrue(any(REASON in x[2] for x in warned), r)

    def test_foreign_record_fails_with_init_fix(self):
        record(self.ws, waive=("coding≠review",))
        r = rows(preflight.check_chain, same(), self.ws)
        bad = [x for x in r if not x[0]]
        self.assertTrue(bad, r)
        self.assertIn("init.py", bad[0][3])

    def test_without_record_rows_still_fail(self):
        r = rows(preflight.check_chain, same(), self.ws)
        self.assertEqual(len([x for x in r if not x[0]]), 1)

    def test_collect_uses_the_workspace_record(self):
        record(self.ws)
        cfg = {**same(), "forge": {"type": "none"}, "workspace": {"ws_dir": self.ws}}
        out = preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: None)
        self.assertFalse([x for x in out if not x[0] and "final_review" in x[1]])
        self.assertTrue([x for x in out if x[0] and "⚠" in x[2]])


LEAD_TABLE = {"coding": "codex", "review": "claude", "final_review": "codex"}


class OverrideLeadRunTest(WsCase):
    def run_lead(self, extra):
        p = os.path.join(self.ws, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write('[roles]\ncoding = "codex"\nreview = "claude"\nfinal_review = "codex"\n' + extra +
                    '[forge]\nrepo = "o/r"\n[forge.accounts]\nadmin = "adm"\nlead = "led"\nbuilder = "bld"\ntest_writer = "tw"\nacceptance = "acc"\nfinal_reviewer = "fin"\nreviewer = "rev"\n')
        complete_marker(self.ws)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.ws,
                                "--base", "main", "--dry-run"])
        return rc, out.getvalue(), err.getvalue()

    def test_confirmed_override_proceeds_with_warning(self):
        record(self.ws, table=LEAD_TABLE)
        rc, out, err = self.run_lead("")
        self.assertEqual(rc, 0, out)
        d = json.loads(out)
        self.assertEqual(d["same_vendor"]["reason"], REASON)
        self.assertTrue(d["same_vendor"]["warnings"])
        self.assertIn(REASON, err)

    def test_agent_written_flag_is_refused(self):
        for with_record in (False, True):
            with self.subTest(with_record=with_record):
                if with_record:
                    record(self.ws, table=LEAD_TABLE)
                rc, out, _ = self.run_lead("allow_same_vendor = true\n")
                self.assertEqual(rc, 1, out)
                self.assertIn("allow_same_vendor", out)

    def test_foreign_record_does_not_waive(self):
        record(self.ws, table=LEAD_TABLE, waive=("coding≠review",))
        rc, out, _ = self.run_lead("")
        self.assertEqual(rc, 1, out)

    def test_no_record_is_refused_as_same_vendor(self):
        rc, out, _ = self.run_lead("")
        self.assertEqual(rc, 1, out)
        self.assertIn("廠牌", out)


class StdinRun(FakeRun):
    def __init__(self):
        super().__init__()
        self.bodies = []

    def __call__(self, cmd, env=None, stdin=None):
        if stdin is not None:
            self.bodies.append(stdin)
        return super().__call__(cmd, env=env, stdin=stdin)


class OverrideCommentTest(unittest.TestCase):
    def setUp(self):
        self.run = StdinRun()
        self.io, _ = mk(self.run)

    def posted(self):
        return [c for c in self.run.cmds() if c[:3] == ["gh", "issue", "comment"]]

    def test_warning_comment_posted_once(self):
        self.run.on("gh", "issue", "view", out=json.dumps([]))
        self.assertTrue(self.io.record_same_vendor(7, REASON, ["final_review≠coding（都是 openai）"]))
        self.assertEqual(len(self.posted()), 1)
        body = " ".join(self.posted()[0]) + "".join(self.run.bodies)
        self.assertIn(REASON, body)
        self.assertIn("final_review", body)

    def test_same_reason_not_posted_twice(self):
        self.run.on("gh", "issue", "view", out=json.dumps(["x\n" + lead_io.same_vendor_marker(REASON) + "\n"]))
        self.assertFalse(self.io.record_same_vendor(7, REASON, ["w"]))
        self.assertEqual(self.posted(), [])

    def test_apply_helper(self):
        calls = []

        class IO:
            def record_same_vendor(self, issue, reason, warnings):
                calls.append((issue, reason, tuple(warnings)))
                return True
        self.assertIsNone(lead_run.apply_same_vendor_warning(IO(), 7, {"same_vendor_override": None, "vendor_warnings": []}))
        self.assertIsNone(lead_run.apply_same_vendor_warning(IO(), 7, {"same_vendor_override": REASON,
                                                                        "vendor_warnings": ["w"]}))
        self.assertEqual(calls, [(7, REASON, ("w",))])

        class Bad:
            def record_same_vendor(self, issue, reason, warnings):
                raise lead_io.GhError("gh 失敗")
        self.assertIn("gh 失敗", lead_run.apply_same_vendor_warning(Bad(), 7, {"same_vendor_override": REASON,
                                                                                "vendor_warnings": ["w"]}))


class OverrideDispatchTest(WsCase):
    ROLES = '[roles]\ncoding="codex"\nfinal_review="codex"\n'
    REST = ('[coordinator]\nname="coord-main"\n'
            '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')

    def dispatch(self, extra=""):
        import coordinator
        import launch_env
        p = os.path.join(self.ws, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(launch_env.prepare(self, self.ROLES + extra + self.REST, self.ws))
        topic_record(self.ws)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = coordinator.main(["dispatch", "--config", p, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                   "--cwd", self.ws, "--state", state_file(self.ws)],
                                  launcher=lambda *a, **k: "i7-claude-lead", now=1)
        return rc, out.getvalue()

    def test_dispatch_reads_the_workspace_record(self):
        record(self.ws)
        rc, out = self.dispatch()
        self.assertEqual(rc, 0, out)

    def test_dispatch_refuses_the_config_flag(self):
        record(self.ws)
        rc, out = self.dispatch("allow_same_vendor=true\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("allow_same_vendor", out)


class OverridePolicyTest(unittest.TestCase):
    CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "issue": 1}
    TARGET = "/w/demo_ws/.herdr-tracks/settings/allow_same_vendor.json"

    def test_agent_cannot_write_the_record(self):
        pol = policy.load()
        self.assertEqual(policy.decide_path(pol, self.TARGET, "write", self.CTX)[0], "deny")
        for cmd in (f"echo x > {self.TARGET}", f"cp /tmp/r.json {self.TARGET}", f"tee {self.TARGET}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(policy.decide_command(pol, "builder", cmd, self.CTX, self.CTX["worktree"])[0], "deny")


if __name__ == "__main__":
    unittest.main()
