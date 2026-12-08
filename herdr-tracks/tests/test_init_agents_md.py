import io
import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, complete_marker, init, snapshot

import agents_md
import init_agents_md
import init_contract
import use_check

TOOL = os.path.join(os.path.dirname(__file__), "..", "init", "init.py")


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class Base(WsCase):
    def setUp(self):
        super().setUp()
        self.src = os.path.join(self.ws, "src")
        subprocess.run(["git", "init", "-q", self.src], check=True)
        init.reset_registry()
        self.addCleanup(init.reset_registry)

    def write(self, name, text, base=None):
        p = os.path.join(base or self.src, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def layout(self, text="# rules\n"):
        self.write("AGENTS.md", text)
        os.symlink("AGENTS.md", os.path.join(self.src, "CLAUDE.md"))

    def check(self):
        return init_agents_md.check(init.Context(self.ws, self.home))

    def item(self):
        return init_agents_md.agents_md_items()[0]


class CheckTest(Base):
    def test_repo_without_agents_md_is_done_without_pr_hint(self):
        st = self.check()
        self.assertEqual(st.state, "done", st.detail)
        self.assertIn("AGENTS.md", st.detail)
        self.assertNotIn("PR", st.detail)
        self.assertEqual(st.fingerprint, "")

    def test_repo_with_only_a_claude_md_file_is_missing_with_pr_hint(self):
        self.write("CLAUDE.md", "# rules\n")
        st = self.check()
        self.assertEqual(st.state, "missing")
        self.assertIn("CLAUDE.md", st.detail)
        self.assertIn("PR", st.detail)

    def test_repo_with_only_a_dangling_claude_md_link_is_missing(self):
        os.symlink("AGENTS.md", os.path.join(self.src, "CLAUDE.md"))
        self.assertEqual(self.check().state, "missing")

    def test_agents_md_with_claude_symlink_is_done_with_fingerprint(self):
        self.layout()
        st = self.check()
        self.assertEqual(st.state, "done", st.detail)
        self.assertRegex(st.fingerprint, r"^sha256:[0-9a-f]{64}$")

    def test_empty_or_blank_agents_md_is_missing(self):
        self.layout("")
        self.assertEqual(self.check().state, "missing")
        self.write("AGENTS.md", "  \n\t\n")
        self.assertEqual(self.check().state, "missing")

    def test_claude_md_regular_file_is_missing(self):
        self.write("AGENTS.md", "# rules\n")
        self.write("CLAUDE.md", "# rules\n")
        st = self.check()
        self.assertEqual(st.state, "missing")
        self.assertIn("CLAUDE.md", st.detail)

    def test_claude_md_absent_is_missing(self):
        self.write("AGENTS.md", "# rules\n")
        self.assertEqual(self.check().state, "missing")

    def test_claude_md_linking_elsewhere_is_missing(self):
        self.write("AGENTS.md", "# rules\n")
        self.write("OTHER.md", "# other\n")
        os.symlink("OTHER.md", os.path.join(self.src, "CLAUDE.md"))
        self.assertEqual(self.check().state, "missing")

    def test_agents_md_linking_outside_the_repo_is_missing(self):
        outside = self.write("outside.md", "# rules\n", base=self.tmp)
        os.symlink(outside, os.path.join(self.src, "AGENTS.md"))
        os.symlink("AGENTS.md", os.path.join(self.src, "CLAUDE.md"))
        self.assertEqual(self.check().state, "missing")

    def test_agents_md_directory_is_missing(self):
        os.makedirs(os.path.join(self.src, "AGENTS.md"))
        os.symlink("AGENTS.md", os.path.join(self.src, "CLAUDE.md"))
        self.assertEqual(self.check().state, "missing")

    def test_src_not_a_repo_is_conflict(self):
        ws = os.path.join(self.tmp, "other_ws")
        os.makedirs(os.path.join(ws, "src"))
        self.assertEqual(init_agents_md.check(init.Context(ws, self.home)).state, "conflict")

    def test_every_inspect_code_has_a_message(self):
        self.assertEqual(set(agents_md.CODES) - {"ok"}, set(init_agents_md.MESSAGES))

    def test_fingerprint_follows_content(self):
        self.layout("# a\n")
        a = self.check().fingerprint
        self.write("AGENTS.md", "# b\n")
        self.assertNotEqual(self.check().fingerprint, a)
        self.assertEqual(agents_md.inspect(self.src)[2], self.check().fingerprint)


class RegistryTest(Base):
    def setUp(self):
        super().setUp()
        self.write("CLAUDE.md", "# rules\n")

    def test_registered_required_and_manual_only(self):
        self.assertIn(init_agents_md.NAME, init_contract.REQUIRED_ITEMS)
        it = {i.name: i for i in init.items()}[init_agents_md.NAME]
        self.assertTrue(it.manual_only)
        self.assertFalse(it.questions)

    def test_skill_version_bumped_for_the_new_required_item(self):
        self.assertGreaterEqual(init_contract.compare_versions(init_contract.skill_version(), "0.4.0"), 0)

    def test_dry_run_action_is_manual_not_write(self):
        plan = init.run(self.ws, registry=[self.item()], home=self.home)
        row = plan["items"][0]
        self.assertEqual((row["state"], row["action"]), ("missing", "manual"))

    def test_apply_with_consent_never_writes_the_repo_and_does_not_fail(self):
        before = snapshot(self.src)
        plan = init.run(self.ws, dry_run=False, consent=True, registry=[self.item()], home=self.home)
        self.assertEqual(snapshot(self.src), before)
        row = plan["items"][0]
        self.assertEqual((row["state"], row["action"]), ("missing", "manual"))
        self.assertFalse(plan["failed"])

    def test_apply_called_directly_is_refused(self):
        ctx = init.Context(self.ws, self.home, consent=True)
        with self.assertRaises(init.InitError):
            self.item().apply(ctx)
        self.assertFalse(os.path.exists(os.path.join(self.src, "AGENTS.md")))

    def test_interactive_mode_does_not_ask_or_write_and_stays_pending(self):
        before = snapshot(self.src)
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY("y\ny\ny\n"), out, home=self.home, registry=[self.item()], env={})
        self.assertEqual(snapshot(self.src), before)
        self.assertEqual(res["approved"], [])
        self.assertEqual(res["code"], 3)
        self.assertIn("PR", out.getvalue())

    def test_cli_apply_yes_reports_manual_and_writes_nothing_in_src(self):
        before = snapshot(self.src)
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws, "--home", self.home, "--only", "agents-md",
                            "--apply", "--yes", "--json"], capture_output=True, text=True,
                           env={k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"})
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual(snapshot(self.src), before)
        row = json.loads(p.stdout)["items"][0]
        self.assertEqual((row["state"], row["action"]), ("missing", "manual"))


class MarkerTest(Base):
    def test_done_item_records_fingerprint_in_marker(self):
        self.layout()
        init.run(self.ws, dry_run=False, consent=True, registry=[self.item()], home=self.home)
        m = init.load_marker(self.ws)
        e = m["items"][init_agents_md.NAME]
        self.assertEqual(e["state"], "done")
        self.assertEqual(e["fingerprint"], self.check().fingerprint)
        self.assertEqual(m["problems"], [])

    def test_changed_content_updates_marker_on_rerun(self):
        self.layout("# a\n")
        init.run(self.ws, dry_run=False, consent=True, registry=[self.item()], home=self.home)
        self.write("AGENTS.md", "# b\n")
        plan = init.run(self.ws, registry=[self.item()], home=self.home)
        self.assertTrue(plan["marker"]["changed"])
        init.run(self.ws, dry_run=False, consent=True, registry=[self.item()], home=self.home)
        self.assertEqual(init.load_marker(self.ws)["items"][init_agents_md.NAME]["fingerprint"], self.check().fingerprint)

    def test_invalid_fingerprint_record_is_a_problem(self):
        complete_marker(self.ws)
        with open(init.marker_path(self.ws), encoding="utf-8") as f:
            d = json.load(f)
        d["items"][init_agents_md.NAME]["fingerprint"] = 5
        with open(init.marker_path(self.ws), "w", encoding="utf-8") as f:
            json.dump(d, f)
        m = init.load_marker(self.ws)
        self.assertNotIn(init_agents_md.NAME, m["items"])
        self.assertTrue(any(init_agents_md.NAME in p for p in m["problems"]))


class UseCheckTest(Base):
    def marker_with(self, fp):
        complete_marker(self.ws)
        with open(init.marker_path(self.ws), encoding="utf-8") as f:
            d = json.load(f)
        d["items"][init_agents_md.NAME]["fingerprint"] = fp
        with open(init.marker_path(self.ws), "w", encoding="utf-8") as f:
            json.dump(d, f)

    def test_unchanged_agents_md_passes_without_warning(self):
        self.layout()
        self.marker_with(self.check().fingerprint)
        res = use_check.check(self.ws)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["warnings"], [])

    def test_changed_agents_md_warns_but_does_not_block(self):
        self.layout("# a\n")
        self.marker_with(self.check().fingerprint)
        self.write("AGENTS.md", "# b\n")
        before = snapshot(self.tmp)
        res = use_check.check(self.ws)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertTrue(res["ok"], res)
        self.assertTrue(any("AGENTS.md" in w for w in res["warnings"]), res)

    def test_removed_or_broken_agents_md_warns_but_does_not_block(self):
        self.layout()
        self.marker_with(self.check().fingerprint)
        os.remove(os.path.join(self.src, "CLAUDE.md"))
        self.write("CLAUDE.md", "# rules\n")
        res = use_check.check(self.ws)
        self.assertTrue(res["ok"], res)
        self.assertTrue(any("AGENTS.md" in w for w in res["warnings"]), res)

    def test_missing_agents_md_item_blocks(self):
        complete_marker(self.ws, states={init_agents_md.NAME: "missing"})
        res = use_check.check(self.ws)
        self.assertFalse(res["ok"])
        self.assertIn(init_agents_md.NAME, res["missing"])

    def test_repo_without_agents_md_passes_init_and_use_check(self):
        complete_marker(self.ws, drop=(init_agents_md.NAME,))
        plan = init.run(self.ws, dry_run=False, consent=True, registry=[self.item()], home=self.home)
        self.assertEqual(plan["items"][0]["state"], "done")
        res = use_check.check(self.ws)
        self.assertTrue(res["ok"], res)
        self.assertNotIn(init_agents_md.NAME, res["missing"])
        self.assertEqual(res["warnings"], [])

    def test_no_recorded_fingerprint_gives_no_warning(self):
        complete_marker(self.ws)
        self.assertEqual(use_check.check(self.ws)["warnings"], [])


if __name__ == "__main__":
    unittest.main()
