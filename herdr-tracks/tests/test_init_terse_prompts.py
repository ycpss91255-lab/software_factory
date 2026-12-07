import io
import unittest

from init_helpers import FakeItem, WsCase, init

import guided
import init_roles
import role_chain
from init_i18n import tr


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def label(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("lowercase only")
    return v


def pick(v):
    v = v.strip()
    if v not in ("red", "blue"):
        raise ValueError("unknown colour")
    return v


QA = guided.Question("qa", "key_a", "i445 prompt A", "i445 help A", label, default="dflt")
QB = guided.Question("qb", "key_b", "i445 prompt B", "i445 help B", pick, default="red")
QB.choices = ("red", "blue")
QC = guided.Question("qc", "key_c", "i445 prompt C", "i445 help C", label, explicit_consent=True)


def prompt_line(out, prompt):
    start = out.index(prompt)
    end = out.index("> ", start) + 2
    return out[start:end]


class OneLineAskTest(unittest.TestCase):
    def ask(self, q, text, default=None):
        out = io.StringIO()
        value = guided._ask_one(q, io.StringIO(text), out, default)
        return value, out.getvalue()

    def test_prompt_is_one_line_with_default_and_choices(self):
        value, out = self.ask(QB, "blue\n", "red")
        self.assertEqual(value, "blue")
        line = prompt_line(out, "i445 prompt B")
        self.assertNotIn("\n", line)
        self.assertIn("[red]", line)
        self.assertIn("red/blue", line)
        self.assertNotIn("\n", out.strip("\n"))

    def test_prompt_shows_default_and_no_help_or_skip_hint(self):
        _, out = self.ask(QA, "abc\n", "dflt")
        self.assertIn("[dflt]", prompt_line(out, "i445 prompt A"))
        self.assertNotIn("i445 help A", out)
        self.assertNotIn(guided.SKIP, out)
        self.assertNotIn("\n", out.strip("\n"))

    def test_explicit_consent_prompt_is_one_line_without_a_default(self):
        _, out = self.ask(QC, "abc\n", None)
        line = prompt_line(out, "i445 prompt C")
        self.assertNotIn("[", line)
        self.assertNotIn("\n", out.strip("\n"))

    def test_invalid_answer_shows_the_error_and_the_rule_then_asks_again(self):
        value, out = self.ask(QB, "green\nblue\n", "red")
        self.assertEqual(value, "blue")
        self.assertIn("unknown colour", out)
        self.assertIn("i445 help B", out)
        self.assertEqual(out.count("i445 prompt B"), 2)

    def test_role_questions_offer_every_agent_as_a_choice(self):
        for q in init_roles._questions():
            self.assertEqual(tuple(getattr(q, "choices", ()) or ()), tuple(role_chain.AGENTS), q.id)
            _, out = self.ask(q, "claude\n", "codex")
            line = prompt_line(out, q.prompt)
            self.assertIn("/".join(role_chain.AGENTS), line, q.id)
            self.assertIn("[codex]", line, q.id)


class SkipHintOnceTest(WsCase):
    def item(self, *qs):
        return guided.question_item("pair", 1, list(qs), "Answer pair?")

    def test_guided_session_lists_skip_once_for_several_questions(self):
        out = io.StringIO()
        guided.session(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home, items=[self.item(QA, QB)], env={})
        self.assertEqual(out.getvalue().count(guided.SKIP), 1)

    def test_item_by_item_interact_lists_skip_once_for_several_questions(self):
        out = io.StringIO()
        init.interact(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home, registry=[self.item(QA, QB)], env={})
        text = out.getvalue()
        self.assertEqual(text.count(guided.SKIP), 1)
        self.assertLess(text.index(guided.SKIP), text.index("i445 prompt A"))

    def test_single_confirmation_lists_skip_once_for_several_questions(self):
        out = io.StringIO()
        init.interact_all(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home,
                          registry=[FakeItem("alpha").item(), self.item(QA, QB)], env={})
        self.assertEqual(out.getvalue().count(guided.SKIP), 1)

    def test_every_flow_says_once_that_enter_takes_the_bracketed_default(self):
        runs = []
        out = io.StringIO()
        guided.session(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home, items=[self.item(QA, QB)], env={})
        runs.append(out.getvalue())
        out = io.StringIO()
        init.interact(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home, registry=[self.item(QA, QB)], env={})
        runs.append(out.getvalue())
        out = io.StringIO()
        init.interact_all(self.ws, FakeTTY("abc\nblue\nn\n"), out, home=self.home,
                          registry=[FakeItem("alpha").item(), self.item(QA, QB)], env={})
        runs.append(out.getvalue())
        hint = guided.skip_once()
        for text in runs:
            self.assertEqual(text.count(hint), 1, text)
            self.assertLess(text.index(hint), text.index("i445 prompt A [dflt]"))


def fixed(name, state, detail, diff="", **kw):
    return init.Item(name, 1, lambda ctx: init.Status(state, detail, diff=diff), f"i445 why {name}?",
                     lambda ctx: None, **kw)


def item_block(text, name):
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.startswith(f"  [{name}]")]
    if len(starts) != 1:
        return starts
    i = starts[0]
    block = [lines[i]]
    for ln in lines[i + 1:]:
        if not ln.startswith("   "):
            break
        block.append(ln)
    return block


class ConfirmScreenLinesTest(WsCase):
    def registry(self):
        return [fixed("i445-bulk", "missing", "i445 bulk detail", diff="d1\nd2\nd3"),
                fixed("i445-risky", "missing", "i445 risky detail", diff="r1\nr2", explicit_consent=True),
                guided.question_item("i445-values", 1, [QA, QB], "i445 why values?"),
                fixed("i445-waive", "missing", "i445 waive final_review≠coding", explicit_consent=True),
                FakeItem("i445-gamma", conflict=True).item(),
                fixed("i445-manual", "missing", "i445 do it by PR", manual_only=True)]

    def plan(self, text="abc\nblue\nn\nn\nn\n"):
        out = io.StringIO()
        init.interact_all(self.ws, FakeTTY(text), out, home=self.home, registry=self.registry(), env={})
        text = out.getvalue()
        return text, text[:text.index(guided.SKIP)]

    def test_every_item_on_the_confirmation_screen_takes_at_most_two_lines(self):
        _, plan = self.plan()
        for name in ("i445-bulk", "i445-risky", "i445-values", "i445-waive", "i445-gamma", "i445-manual"):
            block = item_block(plan, name)
            self.assertTrue(block and isinstance(block[0], str), (name, block, plan))
            self.assertLessEqual(len(block), 2, (name, block))

    def test_confirmation_screen_has_no_per_item_reason_or_rule_text(self):
        _, plan = self.plan()
        self.assertNotIn("i445 why", plan)
        self.assertNotIn("i445 help", plan)

    def test_waive_list_stays_visible_on_the_item_line(self):
        _, plan = self.plan()
        self.assertIn("final_review≠coding", item_block(plan, "i445-waive")[0])

    def test_risky_question_is_one_line_and_its_rule_shows_only_on_invalid_input(self):
        text, _ = self.plan("abc\nblue\nmaybe\nn\nn\nn\n")
        answers = text[text.index(guided.SKIP):]
        start = answers.index("[i445-risky]")
        line = answers[start:answers.index("> ", start) + 2]
        self.assertNotIn("\n", line)
        self.assertIn("[y/n/s]", line)
        self.assertEqual(answers.count("\n  [y/n/s] > "), 0)
        self.assertIn(tr("init.choose_retry", enter=tr("init.retry_enter_typed")), answers)


if __name__ == "__main__":
    unittest.main()
