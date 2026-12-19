import unittest

import test_preflight as fixtures
import preflight


class SuitePermissionTest(unittest.TestCase):
    def test_only_local_status_writer_requires_write(self):
        for writer, extra in (
            ("final_reviewer", {"test_writer": "tw", "acceptance": "acc", "final_reviewer": "fin"}),
            ("acceptance", {"test_writer": "tw", "acceptance": "acc"}),
            ("tester", {}),
        ):
            accounts = dict(fixtures.CFG["forge"]["accounts"], tester="tst", reviewer="rev", **extra)
            for ci, permission, allowed in (
                ("", "TRIAGE", False), ("", "WRITE", True), ("full-suite", "TRIAGE", True)
            ):
                with self.subTest(writer=writer, ci=ci, permission=permission):
                    forge = dict(fixtures.CFG["forge"], accounts=accounts, full_suite_ci_check=ci)
                    perms = {acct: "TRIAGE" for role, acct in accounts.items() if role not in ("admin", "builder")}
                    perms[accounts[writer]] = permission
                    rows = preflight.collect(dict(fixtures.CFG, forge=forge), run=fixtures.fake_run(perms=perms),
                                             settings_files=fixtures.SETTINGS, which=lambda cli: "/bin/" + cli)
                    for role, acct in accounts.items():
                        self.assertIn(f"權限 {role}={acct}", fixtures.names(rows, allowed or role != writer))
