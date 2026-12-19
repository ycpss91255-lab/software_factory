import re
import unittest

from test_suite_verifier import tasks

SCRIPT = re.compile(r"python3\s+(?:-I\s+)?(?:\S*/)?[\w-]*suite[\w-]*\.py\s+")


def has_script(task):
    return any(SCRIPT.search(line) for line in task.splitlines())


class SuiteStatusConfirmTest(unittest.TestCase):
    def test_only_the_final_verifier_gets_the_status_script(self):
        local = tasks()
        final = local.pop("final")
        for mode, assignments in (("local", local), ("ci", tasks("full-suite"))):
            for role, task in assignments.items():
                with self.subTest(mode=mode, role=role):
                    self.assertFalse(has_script(task), "非最終驗證者拿到完整測試腳本指令")
        self.assertTrue(has_script(final), "最終驗證者缺完整測試腳本指令")


if __name__ == "__main__":
    unittest.main()
