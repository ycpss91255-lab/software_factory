import contextlib
import io
import sys
import unittest
from unittest import mock

from init_helpers import FakeItem, WsCase, init
from test_init_single_confirm import FakeTTY


class ConflictExitCodeTest(WsCase):
    def setUp(self):
        super().setUp()
        self.ok, self.bad = FakeItem("alpha"), FakeItem("gamma", conflict=True)

    def reg(self):
        return [self.ok.item(), self.bad.item()]

    def main(self, *extra):
        import init_items
        saved = list(init_items.PROVIDERS)
        self.addCleanup(lambda: (init_items.PROVIDERS.__setitem__(slice(None), saved), init.reset_registry()))
        init_items.PROVIDERS.append(lambda: [self.bad.item()])
        init.reset_registry()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stdin", io.StringIO("")):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", "gamma", *extra])
        return rc, out.getvalue()

    def test_non_tty_dry_run_with_a_conflict_item_exits_pending(self):
        rc, out = self.main()
        self.assertEqual(rc, init.EXIT_PENDING)
        self.assertIn("gamma", out)

    def test_apply_yes_with_a_conflict_item_exits_pending(self):
        with mock.patch("guided.is_agent", lambda *a, **k: False):
            rc, out = self.main("--apply", "--yes")
        self.assertEqual(rc, init.EXIT_PENDING)
        self.assertIn("gamma", out)
        self.assertEqual(self.bad.applied, 0)

    def test_single_confirmation_with_a_conflict_item_exits_pending(self):
        out = io.StringIO()
        res = init.interact_all(self.ws, FakeTTY("y\n"), out, home=self.home, registry=self.reg(), env={})
        self.assertEqual(res["code"], init.EXIT_PENDING)
        self.assertIn("gamma", out.getvalue())
        self.assertEqual(self.bad.applied, 0)

    def test_item_by_item_with_a_conflict_item_exits_pending(self):
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY("y\ny\n"), out, home=self.home, registry=self.reg(), env={})
        self.assertEqual(res["code"], init.EXIT_PENDING)
        self.assertIn("gamma", out.getvalue())
        self.assertEqual(self.bad.applied, 0)


if __name__ == "__main__":
    unittest.main()
