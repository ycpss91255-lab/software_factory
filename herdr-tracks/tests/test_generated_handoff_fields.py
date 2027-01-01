import hashlib
import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

import _paths
import handoff
import herdr_drive
import lead
import lead_run
from test_body_lint import body_lint
from test_generated_handoff import ROLES, SOURCE, PublishedInbox
from test_lead_run import make, ok
from test_red_by_tester_chain import chain_drive, val
from test_two_stage_review import FINAL_PASS, TWO


def conclusion(slot):
    return f"核對完成（{slot}）"


def problems(text):
    return [dict(file="herdr-tracks/use/lead_run.py:1765", issue=text, fix="補上說明", severity="minor",
                 needs_decision="none")]


class GeneratedHandoffFields(unittest.TestCase):
    def run_fields(self, target=None, change=None, always=False, driver_checks=False):
        io, drive = PublishedInbox(), chain_drive()
        drive.on("review-final", ok(FINAL_PASS))
        resolved = dict(TWO, chain=dict(TWO["chain"], test_writers=TWO["chain"]["test_writers"][:1]))
        calls = {slot: [] for slot in ROLES}

        def dispatch(argv):
            rc, raw = drive(argv)
            data = json.loads(raw)
            name = val(argv, "--name")
            slot = next(key for key in ROLES if key in name)
            task = drive.tasks[name][-1]
            calls[slot].append((name, task))
            self.assertLess(len(calls[slot]), 20)
            complete = dict(data["result"], conclusion=conclusion(slot), notes=[SOURCE])
            result = json.loads(json.dumps(complete))
            if change and target in (None, slot) and (always or len(calls[slot]) == 1):
                change(result)
            schema = json.loads(Path(val(argv, "--schema-file")).read_text(encoding="utf-8"))
            if driver_checks and any("conclusion" in error for error in herdr_drive.validate(result, schema)):
                result = complete
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            path = Path(val(argv, "--box")) / f"{name}.{digest}.result.json"
            path.write_text(json.dumps(result), encoding="utf-8")
            return rc, json.dumps(dict(data, result=result))

        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=resolved, patch_id_fn=lambda: io.head)
        worktree = Path(runner.wt_path)
        worktree.mkdir(parents=True, exist_ok=True)
        git = ["git", "-C", str(worktree), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        io.head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        runner.bind(io)
        outcome = lead.run_issue(7, io, max_failures=1)
        return SimpleNamespace(io=io, calls=calls, code=lead_run.exit_code(outcome["status"]))

    def comment(self, run, slot):
        found = [body for body in run.io.sent if conclusion(slot) in body]
        self.assertEqual(len(found), 1, f"{slot} 應送出一則留言")
        return found[0]

    def test_every_generated_comment_follows_writing_rules(self):
        run = self.run_fields()
        for slot in ROLES:
            with self.subTest(slot=slot):
                body = self.comment(run, slot)
                self.assertIn(conclusion(slot), body.strip().splitlines()[0])
                self.assertEqual(body_lint.check_comment(body, "handoff"), [])
        self.assertEqual(run.code, 0, run.io.records[-1:])

    def test_program_supplies_task_hash_round_and_head(self):
        def forge(result):
            result.update(role="builder", phase="build", head_sha="f" * 40, task_hash="0" * 16)

        rounds = {"tester": "tester-r1", "review-spec": "spec-r1", "review-standards": "standards-r1",
                  "review-final": "final-r1"}
        run = self.run_fields("review-spec", forge)
        for slot, expected in ROLES.items():
            with self.subTest(slot=slot):
                body = self.comment(run, slot)
                block = handoff.parse(body)
                self.assertEqual((block["phase"], block["role"], block["pr"]), expected)
                self.assertEqual(block["head_sha"], run.io.head)
                self.assertEqual(block["task_hash"], handoff.parse(run.calls[slot][-1][1])["task_hash"])
                self.assertIn(rounds.get(slot, ""), handoff.before_block(body, handoff.blocks(body)[-1]))

    def test_problem_list_reaches_the_comment(self):
        for slot in ("review-spec", "review-standards", "tester"):
            with self.subTest(slot=slot):
                listed = problems("留言缺少輸入說明")
                run = self.run_fields(slot, lambda result: result.update(findings=listed))
                body = self.comment(run, slot)
                for key in ("file", "issue", "severity"):
                    self.assertIn(listed[0][key], body)
                self.assertEqual(run.code, 0, run.io.records[-1:])

    def test_each_role_corrects_only_the_rejected_field(self):
        email = "person" + "@example.org"
        fields = ("conclusion", "notes", "findings")
        for slot, field, value, leaked in (
            ("test-writer", "notes", [f"{SOURCE} 聯絡 {email}"], email),
            ("builder", "conclusion", "使用 Codex 完成", "使用 Codex 完成"),
            ("tester", "notes", [f"{SOURCE}\n```python\npass\n```"], "```python"),
            ("review-spec", "notes", [SOURCE + "長" * 70000], "長" * 1000),
            ("review-standards", "findings", problems(f"聯絡 {email}"), email),
            ("review-standards", "findings", problems('```json\n{"phase":"build"}\n```'), '{"phase":"build"}'),
            ("review-final", "conclusion", '{"role":"builder"}', '{"role":"builder"}'),
        ):
            with self.subTest(slot=slot, field=field, leaked=leaked[:20]):
                run = self.run_fields(slot, lambda result: result.update({field: value}))
                calls = run.calls[slot]
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][0], calls[1][0])
                named = [key for key in fields if calls[1][1].count(key) > calls[0][1].count(key)]
                self.assertEqual(named, [field])
                self.assertEqual({key: len(rows) for key, rows in run.calls.items() if key != slot},
                                 {key: 1 for key in ROLES if key != slot})
                self.assertEqual(len(run.io.sent), len(ROLES))
                self.comment(run, slot)
                self.assertFalse([body for body in run.io.sent if leaked in body])
                self.assertEqual(run.code, 0, run.io.records[-1:])

    def test_token_in_a_field_is_returned_before_publishing(self):
        token = "gh" + "p_" + "B" * 36
        for slot, field, value in (
            ("builder", "conclusion", f"推送使用 {token}"),
            ("tester", "notes", [f"{SOURCE} 使用 {token}"]),
            ("review-spec", "findings", problems(f"輸出含 {token}")),
        ):
            with self.subTest(slot=slot, field=field):
                run = self.run_fields(slot, lambda result: result.update({field: value}))
                self.assertFalse([slot for body in run.io.sent if token in body])
                self.assertEqual(len(run.calls[slot]), 2)
                first, second = (task for _, task in run.calls[slot])
                self.assertGreater(second.count(field), first.count(field))
                self.comment(run, slot)
                self.assertEqual(run.code, 0, run.io.records[-1:])

    def test_uncorrected_field_stops_without_publishing(self):
        run = self.run_fields("review-spec", lambda result: result.update(conclusion="使用 Codex 核對"), always=True)
        self.assertGreater(len(run.calls["review-spec"]), 1)
        self.assertEqual(len(run.calls["builder"]), 1)
        self.assertEqual(run.code, 2)
        self.assertFalse([body for body in run.io.sent if "使用 Codex 核對" in body])

    def test_omitting_every_comment_field_still_requires_a_comment(self):
        def omit(result):
            del result["conclusion"], result["notes"]

        run = self.run_fields(change=omit, driver_checks=True)
        for slot in ROLES:
            with self.subTest(slot=slot):
                self.comment(run, slot)
        self.assertEqual(run.code, 0, run.io.records[-1:])
