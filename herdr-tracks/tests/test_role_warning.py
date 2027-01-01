from test_role_switch import SwitchCase
import roles


class WarningTest(SwitchCase):
    def test_first_review_warns_without_blocking(self):
        resolved = roles.resolve_all(self.cfg, self.ws)
        self.assertEqual(resolved["chain_vendor_violations"], [])
        self.assertIn("code_review", str(resolved["vendor_warnings"]))
        self.assertIn("coding", str(resolved["vendor_warnings"]))
