"""init 與 use 共用的契約（#287）：必備項目表與 init 註冊表一致，版本比較與標記讀取唯讀。"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
for d in ("shared", "init", "use"):
    sys.path.insert(0, os.path.join(HERE, "..", d))
import init  # noqa: E402
import init_contract  # noqa: E402


class ContractTest(unittest.TestCase):
    def test_required_items_match_init_registry(self):
        self.assertEqual({i.name: i.version for i in init.items()}, dict(init_contract.REQUIRED_ITEMS))

    def test_init_reuses_contract_functions(self):
        self.assertIs(init.load_marker, init_contract.load_marker)
        self.assertIs(init.compare_versions, init_contract.compare_versions)
        self.assertIs(init.skill_version, init_contract.skill_version)

    def test_compare_versions(self):
        self.assertEqual(init_contract.compare_versions("0.1.0", "0.2.0"), -1)
        self.assertEqual(init_contract.compare_versions("1.0.0", "1.0.0"), 0)
        self.assertIsNone(init_contract.compare_versions("x", "1.0.0"))

    def test_load_marker_absent_and_read_only(self):
        with tempfile.TemporaryDirectory() as ws:
            m = init_contract.load_marker(ws)
            self.assertEqual(m["status"], "absent")
            self.assertEqual(os.listdir(ws), [])

    def test_items_lists_required_items(self):
        names = [i.name for i in init_contract.items()]
        self.assertEqual(sorted(names), sorted(init_contract.REQUIRED_ITEMS))


if __name__ == "__main__":
    unittest.main()
