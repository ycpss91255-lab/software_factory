import io
import re
import unittest

from init_helpers import WsCase, init

import guided


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def label(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("lowercase only")
    return v


QA = guided.Question("i456-qa", "i456_key_a", "i456 prompt A", "i456 help A", label, default="dflta")
QB = guided.Question("i456-qb", "i456_key_b", "i456 prompt B", "i456 help B", label, default="dfltb")


def fixed(name, state, detail, diff="", **kw):
    return init.Item(name, 1, lambda ctx: init.Status(state, detail, diff=diff), f"i456 why {name}?",
                     lambda ctx: None, **kw)


NAMES = ("i456-multi", "i456-plain", "i456-gamma", "i456-done", "i456-manual", "i456-ask-a", "i456-ask-b")


def registry():
    return [fixed("i456-multi", "missing", "i456 head\ni456 tail", diff="d1\nd2\nd3"),
            fixed("i456-plain", "missing", "i456 plain detail", diff="p1\np2"),
            fixed("i456-gamma", "conflict", "i456 gamma detail", diff="- a\n+ b"),
            fixed("i456-done", "done", "i456 done detail"),
            fixed("i456-manual", "missing", "i456 by PR", manual_only=True),
            guided.question_item("i456-ask-a", 1, [QA], "i456 why ask a?"),
            guided.question_item("i456-ask-b", 1, [QB], "i456 why ask b?")]


def blocks(text, names):
    lines = text.splitlines()
    out, cur = {}, None
    for ln in lines:
        hit = [n for n in names if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", ln)]
        if hit:
            cur = hit[0]
            out.setdefault(cur, []).append(ln)
        elif cur and ln.startswith("   ") and ln.strip():
            out[cur].append(ln)
        else:
            cur = None
    return out


class DryRunRenderTest(WsCase):
    def text(self):
        plan = init.run(self.ws, dry_run=True, registry=registry(), home=self.home)
        return init.render(plan)

    def test_every_dry_run_item_takes_at_most_two_lines(self):
        text = self.text()
        got = blocks(text, NAMES)
        for name in NAMES:
            self.assertIn(name, got, text)
            self.assertLessEqual(len(got[name]), 2, (name, got[name]))
        self.assertLessEqual(len(text.splitlines()), 2 + 2 * len(NAMES), text)

    def test_multi_line_detail_stays_on_the_item_lines(self):
        got = blocks(self.text(), NAMES)
        self.assertIn("i456 tail", "\n".join(got["i456-multi"]))
        self.assertLessEqual(len(got["i456-multi"]), 2, got["i456-multi"])

    def test_dry_run_items_do_not_repeat_the_reason_or_the_command_hint(self):
        text = self.text()
        self.assertNotIn("i456 why", text)
        self.assertEqual(text.count("init.py --ws"), 1, text)


PREVIEW_NAMES = ("i456-multi", "i456-plain", "i456-ask-a", "i456-ask-b")


class ItemByItemTest(WsCase):
    def run_e(self):
        out = io.StringIO()
        init.interact(self.ws, FakeTTY("y\ny\nabc\nxyz\nn\n"), out, home=self.home, registry=registry(), env={})
        text = out.getvalue()
        start = text.index(init.tr("init.will_write"))
        return text[:text.index("[i456-multi] ")], text[start:text.index(init.tr("init.confirm").strip()[:8], start)]

    def test_opening_plan_takes_at_most_two_lines_per_item(self):
        plan, _ = self.run_e()
        got = blocks(plan, NAMES)
        for name in NAMES:
            self.assertIn(name, got, plan)
            self.assertLessEqual(len(got[name]), 2, (name, got[name]))
        self.assertNotIn("i456 why", plan)

    def test_preview_takes_at_most_two_lines_per_item_and_keeps_multi_line_detail(self):
        _, preview = self.run_e()
        got = blocks(preview, PREVIEW_NAMES[:2])
        for name in PREVIEW_NAMES[:2]:
            self.assertIn(name, got, preview)
            self.assertLessEqual(len(got[name]), 2, (name, got[name]))
        self.assertIn("i456 tail", "\n".join(got["i456-multi"]))
        self.assertLessEqual(len(preview.strip("\n").splitlines()), 1 + 2 * 2 + 2 + 1, preview)


QC = guided.Question("i456-qc", "i456_key_c", "i456 prompt C", "i456 help C", label)


class PendingListTest(WsCase):
    def rows(self):
        reg = [guided.question_item("i456-ask-a", 1, [QA, QB], "i456 why ask a?"),
               guided.question_item("i456-ask-c", 1, [QC], "i456 why ask c?")]
        return guided.pending_list(self.ws, self.home, reg)

    def text(self):
        return guided.render_pending(self.ws, self.rows(), "i456-cmd")

    def test_every_pending_question_takes_at_most_two_lines(self):
        rows, text = self.rows(), self.text()
        self.assertEqual(len(rows), 3)
        got = blocks(text, [r["id"] for r in rows])
        for r in rows:
            self.assertIn(r["id"], got, text)
            self.assertLessEqual(len(got[r["id"]]), 2, (r["id"], got[r["id"]]))
        self.assertLessEqual(len(text.splitlines()), 2 + 2 * len(rows), text)

    def test_each_question_keeps_prompt_default_and_path_without_the_rule(self):
        rows, text = self.rows(), self.text()
        got = blocks(text, [r["id"] for r in rows])
        for r in rows:
            self.assertIn(r["id"], got, text)
            joined = "\n".join(got[r["id"]])
            self.assertIn(r["prompt"], joined)
            self.assertIn(r["path"], joined)
            if r["default"] is not None:
                self.assertIn(f"[{r['default']}]", joined)
        self.assertNotIn("i456 help", text)
        self.assertEqual(text.count("i456-cmd"), 1)

    def test_no_explanation_is_repeated_on_every_question(self):
        rows, text = self.rows(), self.text()
        got = blocks(text, [r["id"] for r in rows])
        for r in rows:
            self.assertIn(r["id"], got, text)
            rest = "\n".join(got[r["id"]])
            for v in (r["item"], r["id"], r["prompt"], r["path"], r["default"] or ""):
                rest = rest.replace(v, "", 1) if v else rest
            self.assertLessEqual(len(rest.strip()), 12, (r["id"], rest))


if __name__ == "__main__":
    unittest.main()
