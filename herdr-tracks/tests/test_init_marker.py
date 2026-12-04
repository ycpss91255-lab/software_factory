"""<ws>/.herdr-tracks/init.json（#250）：項目、各項狀態、skill 版本、完成時間；版本取自 herdr-tracks/VERSION；
損毀或缺欄位時安全處理（不當作已完成，備份後重寫）；沒有變化就不重寫（第二次執行無變更）。"""
import json
import os
import re
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot

VERSION_FILE = os.path.join(os.path.dirname(__file__), "..", "VERSION")


def read(ws):
    with open(os.path.join(ws, ".herdr-tracks", "init.json"), encoding="utf-8") as f:
        return json.load(f)


class VersionTest(unittest.TestCase):
    def test_skill_version_comes_from_the_version_file(self):
        with open(VERSION_FILE, encoding="utf-8") as f:
            want = f.read().strip()
        self.assertRegex(want, r"^\d+\.\d+\.\d+$")
        self.assertEqual(init.skill_version(), want)

    def test_compare_versions(self):
        cv = init.compare_versions
        self.assertEqual(cv("0.1.0", "0.2.0"), -1)
        self.assertEqual(cv("0.2.0", "0.1.9"), 1)
        self.assertEqual(cv("1.0.0", "1.0.0"), 0)
        self.assertEqual(cv("0.10.0", "0.9.0"), 1)          # 數字比較，不是字串比較
        for bad in ("", "x", "1.0", None, "1.0.0-rc1"):
            self.assertIsNone(cv(bad, "1.0.0"), repr(bad))


class LoadMarkerTest(WsCase):
    def put(self, text, raw=False):
        d = os.path.join(self.ws, ".herdr-tracks")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "init.json"), "wb" if raw else "w") as f:
            f.write(text if raw else text)

    def good(self, **over):
        m = {"schema": 1, "skill_version": "0.1.0", "updated_at": "2026-01-01T00:00:00+00:00",
             "items": {"a": {"version": 1, "state": "done", "completed_at": "2026-01-01T00:00:00+00:00"}}}
        m.update(over)
        return json.dumps(m)

    def test_absent(self):
        m = init.load_marker(self.ws)
        self.assertEqual((m["status"], m["items"]), ("absent", {}))

    def test_valid(self):
        self.put(self.good())
        m = init.load_marker(self.ws)
        self.assertEqual(m["status"], "ok")
        self.assertEqual(m["skill_version"], "0.1.0")
        self.assertEqual(m["items"]["a"]["state"], "done")

    def test_corrupt_variants_are_corrupt_with_a_reason_and_hold_no_items(self):
        cases = {"not json": "{oops", "empty": "", "list": "[]", "string": '"x"', "null": "null",
                 "no items": json.dumps({"schema": 1, "skill_version": "0.1.0"}),
                 "items is list": self.good(items=[]),
                 "no version": json.dumps({"schema": 1, "items": {}}),
                 "version not str": self.good(skill_version=1),
                 "bad schema": self.good(schema=99)}
        for label, text in cases.items():
            self.put(text)
            m = init.load_marker(self.ws)
            self.assertEqual(m["status"], "corrupt", label)
            self.assertTrue(m["reason"], label)
            self.assertEqual(m["items"], {}, label)

    def test_non_utf8_bytes_are_corrupt(self):
        self.put(b"\xff\xfe\x00bad", raw=True)
        self.assertEqual(init.load_marker(self.ws)["status"], "corrupt")

    def test_invalid_entries_are_dropped_not_trusted(self):
        bad = {"state": "done", "completed_at": "x"}                        # 缺 version
        items = {"ok": {"version": 1, "state": "done", "completed_at": "t"},
                 "novers": bad, "badstate": {"version": 1, "state": "finished", "completed_at": "t"},
                 "boolver": {"version": True, "state": "done", "completed_at": "t"},
                 "notdict": "done", "donenotime": {"version": 1, "state": "done", "completed_at": None}}
        self.put(self.good(items=items))
        m = init.load_marker(self.ws)
        self.assertEqual(m["status"], "ok")
        self.assertEqual(list(m["items"]), ["ok"])
        self.assertEqual(sorted(p.split(":")[0] for p in m["problems"]),
                         ["badstate", "boolver", "donenotime", "notdict", "novers"])


class WriteMarkerTest(WsCase):
    def setUp(self):
        super().setUp()
        self.a = FakeItem("a")
        self.reg = []
        init.register(self.a.item(), registry=self.reg)

    def apply(self, **kw):
        return init.run(self.ws, dry_run=False, consent=True, registry=self.reg, home=self.home, **kw)

    def test_apply_writes_marker_with_items_version_and_times(self):
        init.register(FakeItem("c", conflict=True).item(), registry=self.reg)
        self.apply(now="2026-05-01T10:00:00+00:00")
        m = read(self.ws)
        self.assertEqual(m["schema"], 1)
        self.assertEqual(m["skill_version"], init.skill_version())
        self.assertEqual(m["updated_at"], "2026-05-01T10:00:00+00:00")
        self.assertEqual(m["items"]["a"], {"version": 1, "state": "done", "completed_at": "2026-05-01T10:00:00+00:00"})
        self.assertEqual(m["items"]["c"], {"version": 1, "state": "conflict", "completed_at": None})

    def test_dry_run_never_writes_the_marker_but_reports_it(self):
        before = snapshot(self.tmp)
        plan = init.run(self.ws, registry=self.reg, home=self.home)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(plan["marker"]["status"], "absent")
        self.assertTrue(plan["marker"]["changed"])
        self.assertFalse(plan["marker"]["written"])

    def test_second_run_changes_nothing_at_all(self):
        self.apply(now="2026-05-01T10:00:00+00:00")
        snap = snapshot(self.tmp)
        plan = self.apply(now="2026-06-01T10:00:00+00:00")
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertFalse(plan["marker"]["changed"])
        self.assertFalse(plan["marker"]["written"])
        self.assertEqual(read(self.ws)["items"]["a"]["completed_at"], "2026-05-01T10:00:00+00:00")

    def test_item_version_bump_updates_the_entry(self):
        self.apply(now="2026-05-01T10:00:00+00:00")
        self.a.version = 2
        self.reg[0] = self.a.item()
        self.apply(now="2026-06-01T10:00:00+00:00")
        e = read(self.ws)["items"]["a"]
        self.assertEqual((e["version"], e["completed_at"]), (2, "2026-06-01T10:00:00+00:00"))

    def test_only_keeps_other_entries(self):
        init.register(FakeItem("b").item(), registry=self.reg)
        self.apply(now="2026-05-01T10:00:00+00:00")
        os.remove(os.path.join(self.ws, ".herdr-tracks", "a.txt"))
        self.apply(only=["b"], now="2026-06-01T10:00:00+00:00")
        self.assertEqual(read(self.ws)["items"]["a"]["state"], "done")     # 沒被選到的項目維持原記錄

    def test_corrupt_marker_is_not_trusted_backed_up_and_rewritten(self):
        d = os.path.join(self.ws, ".herdr-tracks")
        os.makedirs(d)
        with open(os.path.join(d, "init.json"), "w", encoding="utf-8") as f:
            f.write('{"schema": 1, "skill_version": "9.9.9", "items": {"a": {"version": 1, "state": "done"')
        plan = self.apply(now="2026-05-01T10:00:00+00:00")
        self.assertEqual(plan["marker"]["status"], "corrupt")
        self.assertEqual(self.a.applied, 1)                                # 損毀的標記不讓項目被略過
        self.assertEqual(read(self.ws)["skill_version"], init.skill_version())
        backups = [n for n in os.listdir(d) if n.startswith("init.json.corrupt-")]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(d, backups[0]), encoding="utf-8") as f:
            self.assertIn("9.9.9", f.read())

    def test_marker_write_requires_consent(self):
        before = snapshot(self.tmp)
        for c in (None, False, "", "y"):
            with self.assertRaises(init.ConsentRequired, msg=repr(c)):
                init.write_marker(init.Context(self.ws, self.home, c), {"schema": 1, "skill_version": "0.1.0", "items": {}})
            self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
