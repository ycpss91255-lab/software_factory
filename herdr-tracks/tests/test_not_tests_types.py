import _paths  # noqa: F401
import test_not_tests_config as config


class DeclarationTypes(config.WsCase):
    def setUp(self):
        super().setUp()
        config.complete_marker(self.ws)

    def test_empty_values_that_are_not_lists_are_rejected(self):
        for value in ("", False, 0):
            with self.subTest(value=value):
                rc, result = config.DirectoryConfig.check_config(self, value)
                self.assertEqual(rc, 6, result)
                self.assertIn("not_tests", " ".join(result["problems"] + [result["hint"]]))
