import contextlib
import dataclasses
import io
import sys
import unittest
from unittest import mock

from init_helpers import FakeItem, WsCase, init


class ApplyYesMissingExitCodeTest(WsCase):
    def main(self, *its):
        import init_items
        saved = list(init_items.PROVIDERS)
        self.addCleanup(lambda: (init_items.PROVIDERS.__setitem__(slice(None), saved), init.reset_registry()))
        init_items.PROVIDERS.append(lambda: list(its))
        init.reset_registry()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stdin", io.StringIO("")), \
                mock.patch("guided.is_agent", lambda *a, **k: False):
            rc = init.main(["--ws", self.ws, "--home", self.home, *sum((["--only", i.name] for i in its), []),
                            "--apply", "--yes"])
        return rc, out.getvalue()

    def test_apply_yes_leaving_a_missing_item_exits_pending_and_lists_it(self):
        ok = FakeItem("alpha")
        left = dataclasses.replace(FakeItem("delta").item(), manual_only=True)
        rc, out = self.main(ok.item(), left)
        self.assertEqual(rc, init.EXIT_PENDING)
        self.assertIn("delta", out)
        self.assertEqual(ok.applied, 1)

    def test_apply_yes_with_every_item_done_exits_zero(self):
        ok = FakeItem("alpha")
        rc, out = self.main(ok.item())
        self.assertEqual(rc, 0)
        self.assertEqual(ok.applied, 1)


if __name__ == "__main__":
    unittest.main()
