"""issue team 版面（#271）的接線：herdr_drive、lead_run、lead.launch、coordinator 都經 team_layout 取得 pane，不再各自 split；
整組關閉時刪位置表。以假 herdr 驅動。"""
import json
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

TOOLS = os.path.join(HERE, "..", "use")
BOX = tempfile.mkdtemp(prefix="tlw-box-")   # 啟動參數記錄（#351）寫在 <box>：用可寫的暫存目錄


def tearDownModule():
    __import__("shutil").rmtree(BOX, ignore_errors=True)


def drive_args(**kw):
    a = types.SimpleNamespace(name="i7-codex-builder", kind="codex", use_pane=None, tab="i7", split_in=None, gh_user="u",
                              cwd="/w", workspace="w1", model=None, effort=None, box=BOX, research=False)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


class DriveUsesTeamLayoutTest(unittest.TestCase):
    def run_drive(self, a, pane="pX"):
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(hd.time, "sleep"), \
                mock.patch.object(tl, "ensure_slot", return_value={"pane_id": pane, "tab_id": "t", "created": True,
                                                                     "warnings": []}) as ens:
            hd.ensure_agent(a)
        return calls, ens

    def test_tab_path_asks_team_layout_for_role_slot_and_never_splits(self):
        calls, ens = self.run_drive(drive_args())
        ens.assert_called_once()
        args, kw = ens.call_args
        self.assertEqual(args[:2], ("i7", "builder"))
        self.assertEqual(kw["box"] if "box" in kw else args[2], BOX)
        self.assertEqual(kw.get("workspace"), "w1")
        self.assertEqual(kw.get("cwd"), "/w")
        self.assertFalse([c for c in calls if c[:2] == ("pane", "split")])
        self.assertFalse([c for c in calls if c[:2] == ("tab", "create")])
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        self.assertEqual(start[start.index("--pane") + 1], "pX")

    def test_review_names_map_to_reviewer_roles_and_research_flag_passes(self):
        _, ens = self.run_drive(drive_args(name="i7-claude-review-spec", research=True))
        self.assertEqual(ens.call_args[0][1], "reviewer-spec")
        self.assertTrue(ens.call_args[1].get("research"))

    def test_explicit_role_wins(self):
        _, ens = self.run_drive(drive_args(name="i7-agy-x", role="researcher", research=True))
        self.assertEqual(ens.call_args[0][1], "researcher")

    def test_unknown_role_is_an_error_not_a_guess(self):
        with self.assertRaises(RuntimeError):
            self.run_drive(drive_args(name="i7-claude-weird"))

    def test_machine_is_forwarded(self):
        with mock.patch.object(hd, "MACHINE", "Win"):
            _, ens = self.run_drive(drive_args())
        self.assertEqual(ens.call_args[1].get("machine"), "Win")

    def test_use_pane_path_unchanged(self):
        calls, ens = self.run_drive(drive_args(tab=None, use_pane="p9"))
        ens.assert_not_called()

    def test_end_to_end_with_fake_herdr_builds_layout(self):
        fh = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            for role in ("lead", "builder", "tester"):
                tl.ensure_slot("i7", role, box, run=fh)
            self.assertEqual(len(fh.split_calls()), 2)


class LeadRunPassesRoleTest(unittest.TestCase):
    def test_step_argv_has_role_matching_slot(self):
        for name, role in (("i7-codex-builder", "builder"), ("i7-claude-tester", "tester"),
                           ("i7-claude-review-spec", "reviewer-spec"), ("i7-claude-review-standards", "reviewer-standards")):
            self.assertEqual(tl.role_of_agent(name), role)
        src = open(os.path.join(TOOLS, "lead_run.py"), encoding="utf-8").read()
        self.assertIn('"--role"', src)


class LaunchTest(unittest.TestCase):
    def test_launch_gets_root_pane_from_team_layout(self):
        calls = []

        def herdr(*args):
            calls.append(args)
            if args[:2] == ("tab", "list"):
                return {"result": {"tabs": []}}
            if args[:2] == ("tab", "create"):
                return {"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}}
            return {}
        with tempfile.TemporaryDirectory() as box:
            lead.launch(7, "cfg.toml", "w1", "/work/ws/src", "lead-acct", herdr=herdr, sleep=lambda s: None, box=box)
            with open(tl.table_path(box, 7), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["slots"]["lead"], "p1")
        creates = [c for c in calls if c[:2] == ("tab", "create")]
        self.assertEqual(len(creates), 1)
        self.assertIn("--no-focus", creates[0])
        self.assertFalse([c for c in calls if c[:2] == ("pane", "split")])
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        self.assertEqual(start[start.index("--pane") + 1], "p1")


class CoordinatorDispatchTest(unittest.TestCase):
    def test_dispatch_creates_lead_root_via_team_layout_and_starts_in_it(self):
        fh = FakeHerdr()
        started = []

        def run(argv):
            if argv[:2] == ["agent", "start"] or argv[:2] == ["agent", "prompt"]:
                started.append(argv)
                return 0, "{}"
            return fh(argv)
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="/w", box=box)
            self.assertTrue(os.path.exists(tl.table_path(box, 7)))
        self.assertEqual(len([c for c in fh.calls if c[:2] == ["tab", "create"]]), 1)
        self.assertEqual(fh.split_calls(), [])
        st = started[0]
        self.assertEqual(st[st.index("--pane") + 1], "p1")

    def test_dispatch_with_machine_forwards_it(self):
        fh = FakeHerdr()

        def run(argv):
            return fh(argv) if argv[2:4] not in (["agent", "start"], ["agent", "prompt"]) else (0, "{}")
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="/w", machine="Win", box=box)
        self.assertTrue(fh.machines["Win"])


class GroupCloseRemovesTableTest(unittest.TestCase):
    def test_close_verified_deletes_position_table(self):
        fh = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            tl.ensure_slot("i7", "builder", box, run=fh)
            tl.ensure_slot("i8", "lead", box, run=fh)
            self.assertTrue(os.path.exists(tl.table_path(box, 7)))
            coordinator.close_verified(7, fh, box=box)
            self.assertFalse(os.path.exists(tl.table_path(box, 7)))
            self.assertTrue(os.path.exists(tl.table_path(box, 8)))

    def test_close_verified_without_box_still_works(self):
        fh = FakeHerdr()
        res = coordinator.close_verified(7, fh)
        self.assertEqual(res["residual"], [])


class NoDirectSplitInToolsTest(unittest.TestCase):
    """強制方式：版面只能經 team_layout.py 建立；其他工具檔不得自行 pane split／tab create。"""

    def sources(self):
        import _paths
        for fn, path in _paths.code_files():
            with open(path, encoding="utf-8") as f:
                yield fn, f.read()

    def test_tab_create_only_in_team_layout(self):
        for fn, src in self.sources():
            if fn not in ("team_layout.py", "init_launch.py"):    # init_launch：init 的單一 `init` tab（不是 issue team 版面，#292）
                self.assertNotRegex(src, r"""["']tab["']\s*,\s*["']create["']|herdr tab create""", fn)

    def test_pane_split_only_in_allowed_files(self):
        allowed = {"team_layout.py", "preflight.py", "herdr_drive.py", "init_launch.py"}   # preflight：預檢臨時 pane；herdr_drive：--split-in（非 issue team）；init_launch：`init` tab 的新 pane（非 issue team，#292）
        for fn, src in self.sources():
            if fn not in allowed:
                self.assertNotRegex(src, r"""["']pane["']\s*,\s*["']split["']|herdr pane split""", fn)

    def test_herdr_drive_tab_path_has_no_split(self):
        src = open(os.path.join(TOOLS, "herdr_drive.py"), encoding="utf-8").read()
        body = src[src.index("def ensure_agent"):src.index("def main")]
        self.assertNotIn("tab_pane", body)
        self.assertIn("team_layout", body)
        self.assertFalse(re.search(r"def tab_pane", src))


if __name__ == "__main__":
    unittest.main()
