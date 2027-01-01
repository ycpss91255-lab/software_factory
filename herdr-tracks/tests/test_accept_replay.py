import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

IDENT = ("-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", "-c", "commit.gpgsign=false")
TEST_CALC = ("import os, sys, unittest\n"
             "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
             "import calc\n\n\n"
             "class CalcTest(unittest.TestCase):\n"
             "    def test_add(self):\n"
             "        self.assertEqual(calc.add({a}, {b}), {want})\n")
ENV_CALC = ("import os, sys, unittest\n"
            "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
            "import calc\n\n\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual([k for k in os.environ if k.startswith(('HERDR_', 'CLAUDE'))], [])\n"
            "        self.assertEqual(calc.add(1, 2), 3)\n")
TMP_CALC = ("import os, sys, tempfile, unittest\n"
            "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
            "import calc\n\n\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        tmp = os.path.realpath(os.environ['TMPDIR'])\n"
            "        snapshot = os.path.dirname(tmp)\n"
            "        self.assertEqual(os.path.dirname(snapshot), {box!r})\n"
            "        self.assertTrue(os.path.basename(snapshot).startswith('replay.'))\n"
            "        self.assertEqual(os.path.realpath(tempfile.gettempdir()), tmp)\n"
            "        self.assertEqual(calc.add(1, 2), 3)\n")
NOISY_CALC = ("import os, sys, unittest\n"
              "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
              "import calc\n\n\n"
              "class CalcTest(unittest.TestCase):\n"
              "    def test_add(self):\n"
              "        print('\\n'.join(f'noise-{i:02d}' for i in range(1, 31)))\n"
              "        self.assertEqual(calc.add(1, 2), 3)\n")
TWO_CALC = ("import os, sys, unittest\n"
            "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
            "import calc\n\n\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(calc.add(1, 2), 3)\n"
            "{double}")
DOUBLE = ("\n    def test_double(self):\n"
          "        self.assertEqual(calc.double(2), 4)\n")
FULL_SUITE = "PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s tests -q"
DISCOVER = "PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s tests -p test_calc.py"


def accept(argv):
    from accept import main
    with contextlib.redirect_stdout(io.StringIO()) as output:
        status = main(argv)
    return status, output.getvalue()


def red_message(cmd, summary="FAILED (failures=1)"):
    return (f"test(calc): red — add 相加（#1）\n\n指令：\n  {cmd}\n\n失敗輸出摘要：\n  {summary}\n\n"
            "為何因預期原因失敗：\n  add 尚未實作\n\n對應 seam：calc.add\n")


def green_message(*reds):
    lines = "\n".join(f"Red: {sha}" for sha in reds)
    return f"feat(calc): add 相加（#1）\n\n指令：\n  同紅燈\n\n通過輸出：\n  OK\n\n{lines}\n"


class ReplayRepo:
    def __init__(self, case):
        self.root = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, self.root, True)
        self.repo = os.path.join(self.root, "repo")
        self.box = os.path.join(self.root, "box")
        self.wt = os.path.join(self.root, "wt")
        os.makedirs(self.box)
        self.git("init", "-q", "-b", "base", self.repo, cwd=self.root)
        self.write("calc.py", "def add(a, b):\n    return 0\n")
        self.write("sub/calc.py", "def add(a, b):\n    return 0\n")
        self.commit("chore: 初始（#1）")
        self.git("worktree", "add", "-q", "-b", "topic", self.wt)

    def git(self, *args, cwd=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        out = subprocess.run(["git", *IDENT, *args], cwd=cwd or self.repo, env=env, capture_output=True,
                             text=True, check=True)
        return out.stdout.strip()

    def write(self, rel, text, where=None):
        path = os.path.join(where or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, message, where=None):
        self.git("add", "-A", cwd=where or self.repo)
        self.git("commit", "-q", "-m", message, cwd=where or self.repo)
        return self.git("rev-parse", "HEAD", cwd=where or self.repo)

    def red(self, cmd=DISCOVER, a=1, b=2, want=3, rel="tests/test_calc.py"):
        self.write(rel, TEST_CALC.format(a=a, b=b, want=want), self.wt)
        return self.commit(red_message(cmd), self.wt)

    def green(self, *reds, body="def add(a, b):\n    return a + b\n", rel="calc.py"):
        self.write(rel, body, self.wt)
        return self.commit(green_message(*reds), self.wt)

    def state(self):
        return (self.git("rev-parse", "HEAD", cwd=self.wt), self.git("status", "--porcelain", cwd=self.wt),
                self.git("worktree", "list", "--porcelain"), self.git("for-each-ref"))

    def replay(self, *extra):
        return accept(["--replay", "--worktree", self.wt, "--branch", "topic", "--base", "base",
                       "--box", self.box, *extra])


class BatsReplayTest(unittest.TestCase):
    def test_bats_replay_distinguishes_notes_from_parenthesized_names(self):
        path = "test/bats/unit/a_spec.bats"
        for summary, failed, expected in (
            ("name A（沒有對應的步驟）", "name A", 0),
            ("name A（沒有對應的步驟）", "name AB", 1),
            ("name A（本機）", "name A（本機）", 0),
            ("name A（本機）", "name A", 1),
        ):
            with self.subTest(summary=summary, failed=failed):
                r = ReplayRepo(self)
                names = ("name A", "name AB", "name A（本機）")
                r.write(path, "".join(f'@test "{name}" {{ false; }}\n' for name in names), r.wt)
                number = names.index(failed) + 1
                red = r.commit(red_message(f"just test bats-path {path}", f"not ok {number} {summary}"), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("just", (
                    "#!/bin/sh\n"
                    f'[ "$*" = "test bats-path {path}" ] || exit 2\n'
                    f"if [ -f fixed ]; then echo 'ok {number} {failed}'; exit 0; fi\n"
                    f"echo 'not ok {number} {failed}'\nexit 1\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, log = r.replay()
                self.assertIn("紅 退出碼 1", log)
                self.assertIn("綠 退出碼 0", log)
                self.assertEqual(status, expected, log)

    def test_bats_replay_removes_only_the_note_after_a_parenthesized_name(self):
        path = "test/bats/unit/a_spec.bats"
        for failed, expected in (("name A（本機）", 0), ("name A", 1)):
            with self.subTest(failed=failed):
                r = ReplayRepo(self)
                r.write(path, '@test "name A" { false; }\n@test "name A（本機）" { false; }\n', r.wt)
                red = r.commit(red_message(f"just test bats-path {path}",
                                           "not ok 2 name A（本機）（沒有對應的步驟）"), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("just", (
                    "#!/bin/sh\n"
                    f'[ "$*" = "test bats-path {path}" ] || exit 2\n'
                    f"if [ -f fixed ]; then echo 'ok 2 {failed}'; exit 0; fi\n"
                    f"echo 'not ok 2 {failed}'\nexit 1\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, log = r.replay()
                self.assertIn("紅 退出碼 1", log)
                self.assertIn("綠 退出碼 0", log)
                self.assertEqual(status, expected, log)

    def test_bats_replay_removes_only_the_note_after_a_timing_like_name(self):
        path = "test/bats/unit/a_spec.bats"
        for summary, expected in (
            ("finish in 7ms（沒有對應的步驟）", 0),
            ("finish（沒有對應的步驟）", 1),
        ):
            with self.subTest(summary=summary):
                r = ReplayRepo(self)
                r.write(path, '@test "finish in 7ms" { false; }\n', r.wt)
                red = r.commit(red_message(f"just test bats-path {path}", f"not ok 1 {summary}"), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("just", (
                    "#!/bin/sh\n"
                    f'[ "$*" = "test bats-path {path}" ] || exit 2\n'
                    "if [ -f fixed ]; then echo 'ok 1 finish in 7ms in 5ms'; exit 0; fi\n"
                    "echo 'not ok 1 finish in 7ms in 5ms'\nexit 1\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, log = r.replay()
                self.assertIn("紅 退出碼 1", log)
                self.assertIn("綠 退出碼 0", log)
                self.assertEqual(status, expected, log)

    def test_green_replays_latest_premise_while_red_keeps_original_failure(self):
        path = "test/bats/unit/run_sh_spec.bats"
        for revisions, expected in (
            (("true",), 0),
            (("true", "false"), 1),
            (("",), 1),
            (('@test "renamed" { true; }',), 1),
        ):
            with self.subTest(revisions=revisions):
                r = ReplayRepo(self)
                original = '@test "opens" { false; }\n'
                r.write(path, original, r.wt)
                red = r.commit(red_message(f"just test bats-path {path}", "not ok 1 opens"), r.wt)
                r.green(red, rel="fixed", body="done\n")
                for revision in revisions:
                    content = original.replace("false", revision) if revision in ("true", "false") else revision
                    r.write(path, content, r.wt)
                    premise = r.commit("test(calc): premise — 調整開啟案例（#1）\n\n原因：修正環境假設。", r.wt)
                r.write("test/bats/unit/other_spec.bats", '@test "other" { true; }\n', r.wt)
                r.commit("test(calc): premise — 補充其他案例（#1）\n\n原因：補足其他環境。", r.wt)
                r.write("just", (
                    "#!/bin/sh\n"
                    f"if grep -q 'false;' {path}; then echo 'not ok 1 opens'; exit 1; fi\n"
                    "echo 'ok 1 opens'\nexit 0\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, log = r.replay()
                self.assertEqual(status, expected, log)
                if revisions[-1] in ("true", "false"):
                    self.assertIn(red[:7], log)
                    self.assertIn("紅 退出碼 1", log)
                    self.assertIn(f"綠 退出碼 {expected}", log)
                    self.assertIn(premise[:7], log)

    def test_bats_replay_matches_literal_failed_case_without_number_or_timing(self):
        path = "test/bats/unit/run_sh_spec.bats"
        command = f"just test bats-path {path}"
        for summary, output, expected in (
            ("opens", "not ok 1 opens", 0),
            ("opens (", "not ok 3 opens (", 0),
            ("opens in 50ms", "not ok 2 opens in 7ms", 0),
            ("opens #1 in debug in 50ms # timeout after 1s",
             "not ok 2 opens #1 in debug in 7ms # timeout after 1s", 0),
            ("opens #1 in debug in 50ms # timeout after 1s",
             "not ok 2 opens #2 in debug in 7ms # timeout after 1s", 1),
            ("opens", "not ok 1 opens another", 1),
            ("opens", "ok 1 opens\nnot ok 2 closes", 1),
            ("opens .", "not ok 1 opens x", 1),
        ):
            with self.subTest(summary=summary, output=output):
                r = ReplayRepo(self)
                r.write(path, '@test "opens" { true; }\n', r.wt)
                red = r.commit(red_message(command, f"not ok 1 {summary}"), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("just", (
                    "#!/bin/sh\n"
                    f'[ "$*" = "test bats-path {path}" ] || exit 2\n'
                    "if [ -f fixed ]; then echo 'ok 1 opens'; exit 0; fi\n"
                    f"echo '{output}'\nexit 1\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, log = r.replay()
                self.assertIn("紅 退出碼 1", log)
                self.assertIn("綠 退出碼 0", log)
                self.assertEqual(status, expected, log)


class ReplayPassTest(unittest.TestCase):
    def test_green_uses_reviewed_head_only_when_premise_fails(self):
        stricter = TEST_CALC.format(a=1, b=2, want=4)
        for revision, result, expected in (
            (stricter, "4", 0),
            (stricter, "5", 1),
            (TEST_CALC.format(a=2, b=1, want=3), "0", 0),
            (None, "0", 0),
        ):
            with self.subTest(revision=revision, result=result):
                r = ReplayRepo(self)
                red = r.red()
                green = r.green(red, body="def add(a, b):\n    return 3\n")
                if revision:
                    r.write("tests/test_calc.py", revision, r.wt)
                    premise = r.commit("test(calc): premise — 調整相加案例（#1）\n\n原因：驗證其他輸入。", r.wt)
                r.write("calc.py", f"def add(a, b):\n    return {result}\n", r.wt)
                head = r.commit("fix(calc): 調整相加結果（#1）", r.wt)

                status, out = r.replay("--head", head)

                self.assertEqual(status, expected, out)
                self.assertIn(f"綠 退出碼 {expected}", out)
                if revision == stricter:
                    self.assertRegex(out, rf"(?im)^.*(?:綠|head|改用|採用).*{head[:7]}")
                    self.assertIn(premise[:7], out)
                    self.assertRegex(out, r"premise.*(?:未通過|不通過|失敗|退出碼 1)")
                    if expected:
                        self.assertIn("AssertionError: 5 != 4", out)
                else:
                    self.assertRegex(out, rf"(?m)^.*採用.*{(premise if revision else green)[:7]}.*premise")

    def test_reviewed_head_boundaries_after_a_failing_premise(self):
        path = "tests/test_calc.py"
        stricter = TEST_CALC.format(a=2, b=2, want=4)
        solved = "def add(a, b):\n    return a + b\n"
        for name, revisions, final, expected, reason in (
            ("two_failing_premises", (stricter, TEST_CALC.format(a=3, b=2, want=5)), None, 0, None),
            ("premise_is_head", (stricter,), None, 1, "審查對象"),
            ("unparsable_head", (stricter,), stricter + "(\n", 1, "無法解析"),
            ("red_case_renamed", (stricter,), stricter.replace("test_add", "test_sum"), 1, "test_add"),
        ):
            with self.subTest(name=name):
                r = ReplayRepo(self)
                r.green(r.red(), body="def add(a, b):\n    return 3\n")
                for revision in revisions:
                    r.write(path, revision, r.wt)
                    premise = r.commit("test(calc): premise — 調整相加案例（#1）\n\n原因：驗證其他輸入。", r.wt)
                head = premise
                if name != "premise_is_head":
                    r.write("calc.py", solved, r.wt)
                    r.write(path, final or revisions[-1], r.wt)
                    head = r.commit("fix(calc): 支援其他輸入（#1）", r.wt)

                status, out = r.replay("--head", head)

                self.assertEqual(status, expected, out)
                adopted = premise if expected else head
                self.assertRegex(out, rf"(?m)^.*採用.*{adopted[:7]}.*premise {premise[:7]}.*未通過")
                if reason:
                    self.assertRegex(out, rf"(?m)^.*採用.*未通過.*{reason}")

    def test_added_premise_case_is_judged_by_the_same_cases_at_reviewed_head(self):
        path = "test/bats/unit/a_spec.bats"
        first, added = '@test "opens" { false; }\n', '@test "closes" { false; }\n'
        for name, fixed, spec, expected in (
            ("fixed", True, first + added, 0),
            ("still_failing", False, first + added, 1),
            ("red_case_removed", True, added, 1),
            ("added_case_removed", False, first, 1),
        ):
            with self.subTest(name=name):
                r = ReplayRepo(self)
                r.write(path, first, r.wt)
                red = r.commit(red_message(f"just test bats-path {path}", "not ok 1 opens"), r.wt)
                r.green(red, rel="opens", body="done\n")
                r.write(path, first + added, r.wt)
                premise = r.commit("test(calc): premise — 補上關閉案例（#1）\n\n原因：補足關閉情境。", r.wt)
                r.write("closes" if fixed else "README.md", "done\n", r.wt)
                r.write(path, spec, r.wt)
                head = r.commit("fix(calc): 補齊關閉行為（#1）", r.wt)
                r.write("just", (
                    "#!/bin/sh\n"
                    f'[ "$*" = "test bats-path {path}" ] || exit 2\n'
                    "code=0\n"
                    "for name in opens closes; do\n"
                    f'  grep -q "\\"$name\\"" {path} || continue\n'
                    '  if [ -f "$name" ]; then echo "ok 1 $name"; else echo "not ok 1 $name"; code=1; fi\n'
                    "done\nexit $code\n"
                ), r.root)
                Path(r.root, "just").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": r.root + os.pathsep + os.environ["PATH"]}):
                    status, out = r.replay("--head", head)

                self.assertEqual(status, expected, out)
                if spec == first + added:
                    self.assertIn(premise[:7], out)
                    self.assertIn(f"綠 退出碼 {expected}", out)
                    self.assertRegex(out, rf"(?im)^.*(?:綠|head|改用|採用).*{head[:7]}")
                    self.assertRegex(out, r"premise.*(?:未通過|不通過|失敗|退出碼 1)")

    def test_unittest_green_replays_the_corrected_premise(self):
        r = ReplayRepo(self)
        red = r.red(want=4)
        r.green(red)
        r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), r.wt)
        premise = r.commit("test(calc): premise — 修正相加案例（#1）\n\n原因：預期值寫錯。", r.wt)
        r.write("tests/test_other.py", "import unittest\n", r.wt)
        r.commit("test(calc): premise — 補充其他案例（#1）\n\n原因：補足其他環境。", r.wt)

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn(red[:7], out)
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("AssertionError: 0 != 4", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertIn(premise[:7], out)

    def test_premise_removing_a_red_test_after_green_keeps_the_original_verdict(self):
        for rename in (False, True):
            for passing in (False, True):
                with self.subTest(rename=rename, passing=passing):
                    r = ReplayRepo(self)
                    r.write("tests/test_calc.py", TWO_CALC.format(double=DOUBLE), r.wt)
                    red = r.commit(red_message(DISCOVER), r.wt)
                    result = "a * 2" if passing else "a"
                    green = r.green(red, body=f"def add(a, b):\n    return a + b\n\ndef double(a):\n    return {result}\n")
                    kept = DOUBLE.replace("test_double", "test_twice").replace("4)", "calc.double(2))") if rename else ""
                    r.write("tests/test_calc.py", TWO_CALC.format(double=kept), r.wt)
                    r.commit("test(calc): premise — 調整倍增案例（#1）\n\n原因：倍增需求改變。", r.wt)

                    status, out = r.replay()

                    self.assertEqual(status, 0 if passing else 1, out)
                    verdict = "通過" if passing else "不通過"
                    self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：{verdict}")
                    self.assertNotIn("已由 premise 撤回", out)

    def test_premise_after_base_sync_skips_replay_only_without_extra_code(self):
        for extra in (False, True):
            with self.subTest(extra=extra):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3))
                r.commit("chore: 既有測試（#1）")
                r.git("merge", "--ff-only", "base", cwd=r.wt)
                r.write("tests/test_calc.py", TEST_CALC.format(a=0, b=0, want=0), r.wt)
                r.commit("test(calc): premise — 改用零值案例（#1）\n\n原因：目前只支援零值輸入。", r.wt)
                r.write("sub/calc.py", "def add(a, b):\n    return a + b\n")
                r.commit("feat(sub): 支援加法（#1）")
                r.git("merge", "--no-commit", "--no-ff", "base", cwd=r.wt)
                if extra:
                    r.write("calc.py", "def add(a, b):\n    return a * b\n", r.wt)
                r.commit("Merge branch 'base'", r.wt)

                status, out = r.replay()
                self.assertEqual(status, 1 if extra else 0, out)
                self.assertEqual(os.listdir(r.box), [])

    def test_premise_sync_merge_must_keep_base_content_of_an_existing_implementation(self):
        for rewritten in (False, True):
            with self.subTest(rewritten=rewritten):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3))
                r.commit("chore: 既有測試（#1）")
                r.git("merge", "--ff-only", "base", cwd=r.wt)
                r.write("tests/test_calc.py", TEST_CALC.format(a=0, b=0, want=0), r.wt)
                r.commit("test(calc): premise — 改用零值案例（#1）\n\n原因：目前只支援零值輸入。", r.wt)
                r.write("sub/calc.py", "def add(a, b):\n    return a + b\n")
                r.commit("feat(sub): 支援加法（#1）")
                r.git("merge", "--no-commit", "--no-ff", "base", cwd=r.wt)
                if rewritten:
                    r.write("sub/calc.py", "def add(a, b):\n    return a * b\n", r.wt)
                r.commit("Merge branch 'base'", r.wt)

                status, out = r.replay()
                self.assertEqual(status, 1 if rewritten else 0, out)
                self.assertEqual(os.listdir(r.box), [])

    def test_premise_only_range_needs_no_failing_snapshot(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), r.wt)
        base = r.commit("chore: 既有測試（#1）", r.wt)
        r.write("tests/test_calc.py", TEST_CALC.format(a=0, b=0, want=0), r.wt)
        r.commit("test(calc): premise — 改用零值案例（#1）\n\n原因：目前只支援零值輸入。", r.wt)

        status, out = r.replay("--base", base)

        self.assertEqual(status, 0, out)
        self.assertEqual(os.listdir(r.box), [])

    def test_each_pair_fails_at_red_and_passes_at_green_in_a_box_snapshot_that_is_removed(self):
        r = ReplayRepo(self)
        red1 = r.red()
        green1 = r.green(red1)
        sub_cmd = ("cd sub && PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s tests -p 'test_calc.py'"
                   " 2>&1 | tail -n 5")
        red2 = r.red(sub_cmd, rel="sub/tests/test_calc.py")
        green2 = r.green(red2, rel="sub/calc.py")
        before = r.state()

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        for red, green in ((red1, green1), (red2, green2)):
            self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")
        self.assertIn("退出碼 1", out)
        self.assertIn("退出碼 0", out)
        self.assertIn("紅綠重跑通過（2 組）", out)
        self.assertEqual(os.listdir(r.box), [])
        self.assertEqual(r.state(), before)

    def test_one_green_may_close_several_reds(self):
        r = ReplayRepo(self)
        red1 = r.red()
        red2 = r.red(a=2, b=2, want=4)
        green = r.green(red1, red2)

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn(f"紅 {red1[:12]}", out)
        self.assertIn(f"紅 {red2[:12]}", out)
        self.assertEqual(out.count(f"綠 {green[:12]}"), 2)
        self.assertEqual(os.listdir(r.box), [])


class ReplayRejectTest(unittest.TestCase):
    def assert_rejected(self, r, *needles):
        before = r.state()
        status, out = r.replay()
        self.assertEqual(status, 1, out)
        self.assertIn("紅綠重跑不通過", out)
        for needle in needles:
            self.assertIn(needle, out)
        self.assertEqual(os.listdir(r.box), [])
        self.assertEqual(r.state(), before)
        return out

    def test_red_that_already_passes_is_rejected(self):
        r = ReplayRepo(self)
        red = r.red(a=0, b=0, want=0)
        green = r.green(red)
        self.assert_rejected(r, f"紅 {red[:12]} 綠 {green[:12]}：不通過", "紅 退出碼 0")

    def test_green_that_still_fails_is_rejected(self):
        r = ReplayRepo(self)
        red = r.red()
        green = r.green(red, body="def add(a, b):\n    return a - b\n")
        out = self.assert_rejected(r, f"紅 {red[:12]} 綠 {green[:12]}：不通過")
        self.assertNotIn("綠 退出碼 0", out)

    def test_unsupported_command_shape_is_rejected_with_the_reason(self):
        r = ReplayRepo(self)
        red = r.red("bash run_tests.sh")
        r.green(red)
        self.assert_rejected(r, "無法重跑", "python3 [-I] -m unittest")

    def test_range_without_pairs_is_rejected(self):
        r = ReplayRepo(self)
        r.write("README.md", "x\n", r.wt)
        r.commit("docs: 說明（#1）", r.wt)
        self.assert_rejected(r, "沒有紅綠 commit 對")

    def test_premise_does_not_let_an_unpaired_implementation_pass_replay(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", TEST_CALC.format(a=0, b=0, want=0), r.wt)
        r.commit("test(calc): premise — 改用零值案例（#1）\n\n原因：目前只支援零值輸入。", r.wt)

        status, out = r.replay()
        self.assertEqual(status, 0, out)

        r.write("calc.py", "def add(a, b):\n    return a * b\n", r.wt)
        r.commit("chore(calc): 改相加實作（#1）", r.wt)
        self.assert_rejected(r, "沒有紅綠 commit 對")

    def test_red_line_pointing_outside_the_branch_is_rejected(self):
        r = ReplayRepo(self)
        base = r.git("rev-parse", "HEAD")
        r.green(base)
        self.assert_rejected(r, "無法重跑", "不是本分支")


class ReplayHermeticTest(unittest.TestCase):
    def test_replayed_commands_do_not_see_the_callers_agent_session_variables(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", ENV_CALC, r.wt)
        red = r.commit(red_message(DISCOVER), r.wt)
        green = r.green(red)
        session = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_TEST_LANG_CONFIG": "/nonexistent", "CLAUDECODE": "1"}

        with mock.patch.dict(os.environ, session):
            status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")

    def test_replayed_commands_use_a_tmpdir_inside_the_snapshot_under_box_replay(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", TMP_CALC.format(box=os.path.join(os.path.realpath(r.box), "replay")), r.wt)
        red = r.commit(red_message(DISCOVER), r.wt)
        green = r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")
        self.assertEqual(os.listdir(r.box), [])


    def test_replay_dir_holding_other_entries_is_kept_and_only_the_snapshot_is_removed(self):
        r = ReplayRepo(self)
        red = r.red()
        r.green(red)
        other = os.path.join(r.box, "replay", "replay.other")
        os.makedirs(other)

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertEqual(os.listdir(r.box), ["replay"])
        self.assertEqual(os.listdir(os.path.join(r.box, "replay")), ["replay.other"])

class ReplayOutputTest(unittest.TestCase):
    def test_each_side_shows_its_result_lines_and_a_bounded_tail(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", NOISY_CALC, r.wt)
        red = r.commit(red_message(DISCOVER), r.wt)
        r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        red_part, green_part = out.split("紅 退出碼 1", 1)[1].split("綠 退出碼 0", 1)
        self.assertIn("FAILED (failures=1)", red_part)
        self.assertRegex(green_part, r"(?m)^\s.*\bOK\b")
        for part in (red_part, green_part):
            self.assertRegex(part, r"Ran 1 test\b")
            self.assertIn("noise-30", part)
            self.assertNotIn("noise-05", part)


class ReplayRedReasonTest(unittest.TestCase):
    def test_python_replay_ignores_tap_in_mixed_summary(self):
        for runner, failure in (
            ("unittest", "FAIL: test_demo"),
            ("pytest", "FAILED tests/test_calc.py::test_demo"),
        ):
            for output, expected, reason in (
                (failure, 0, "符合"),
                ("not ok 1 opens", 1, "不符"),
            ):
                with self.subTest(runner=runner, output=output):
                    r = ReplayRepo(self)
                    r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                    command = f"python3 -I -m {runner}"
                    red = r.commit(red_message(command, f"{failure}\n  not ok 1 opens"), r.wt)
                    r.green(red, rel="fixed", body="done\n")
                    r.write("python3", (
                        "#!/bin/sh\n"
                        f'[ "$*" = "-I -m {runner}" ] || exit 2\n'
                        "if [ -f fixed ]; then exit 0; fi\n"
                        f"echo '{output}'\nexit 1\n"
                    ), r.root)
                    stub = Path(r.root, "python3")
                    stub.chmod(0o755)
                    with mock.patch.object(sys, "executable", str(stub)):
                        status, log = r.replay()
                    self.assertIn("紅 退出碼 1", log)
                    self.assertIn("綠 退出碼 0", log)
                    self.assertEqual(status, expected, log)
                    self.assertRegex(log, rf"紅燈原因：{reason}.*test_demo")

    def test_pytest_result_line_ignores_names_in_its_assertion(self):
        for named, quoted, expected in (("test_demo", "test_inner", 0), ("test_other", "test_demo", 1)):
            with self.subTest(named=named):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                summary = (f"FAILED tests/test_calc.py::{named} - "
                           f"AssertionError: 'x' not found in 'FAIL: {quoted}'")
                r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    "echo 'FAILED tests/test_calc.py::test_demo - assert False'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, expected, out)
                if expected:
                    self.assertRegex(out, r"紅燈原因：不符.*test_other")
                else:
                    self.assertIn("紅燈原因：符合（test_demo）", out)
                    self.assertNotRegex(out, r"紅燈原因：.*test_inner")

    def test_pytest_message_node_does_not_change_the_replay_verdict(self):
        failed = "FAILED tests/test_calc.py::test_demo - assert False"
        for summary, output, expected, reason in (
            (f"ERROR tests/test_other.py - AssertionError: 'tests/test_x.py::test_inner'\n  {failed}",
             failed, 0, "紅燈原因：符合（test_demo）"),
            ("FAILED tests/test_x.py::test_inner - assert False",
             "FAILED tests/test_calc.py::test_demo - AssertionError: tests/test_x.py::test_inner",
             1, "紅燈原因：不符"),
        ):
            with self.subTest(summary=summary):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    f"echo '{output}'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, expected, out)
                self.assertIn(reason, out)

    def test_pytest_error_log_mention_is_not_a_failure(self):
        for summary, expected in (("ERROR tests/test_x.py::test_inner", 1),
                                  ("FAILED tests/test_calc.py::test_demo", 0)):
            with self.subTest(summary=summary):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                red = r.commit(red_message("python3 -I -m pytest", summary), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    "echo 'ERROR could not load tests/test_x.py::test_inner'\n"
                    "echo 'FAILED tests/test_calc.py::test_demo - assert False'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, expected, out)
                if expected:
                    self.assertRegex(out, r"紅燈原因：不符.*test_inner")
                else:
                    self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_marker_before_prose_is_not_a_failure(self):
        for mention in ("ERROR    app:calc.py:3 cannot run tests/test_calc.py::test_inner",
                        "FAILED to load tests/test_calc.py::test_inner"):
            for named, expected in (("test_inner", 1), ("test_demo", 0)):
                with self.subTest(mention=mention, named=named):
                    r = ReplayRepo(self)
                    r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                    summary = f"FAILED tests/test_calc.py::{named} - assert False"
                    r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                    r.write("python3", (
                        "#!/bin/sh\n"
                        '[ "$*" = "-I -m pytest" ] || exit 2\n'
                        "if [ -f fixed ]; then exit 0; fi\n"
                        f"echo '{mention}'\n"
                        "echo 'FAILED tests/test_calc.py::test_demo - assert False'\nexit 1\n"
                    ), r.root)
                    stub = Path(r.root, "python3")
                    stub.chmod(0o755)
                    with mock.patch.object(sys, "executable", str(stub)):
                        status, out = r.replay()
                    self.assertIn("紅 退出碼 1", out)
                    self.assertIn("綠 退出碼 0", out)
                    self.assertEqual(status, expected, out)
                    if expected:
                        self.assertRegex(out, r"紅燈原因：不符.*test_inner")
                    else:
                        self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_result_quoted_with_indent_in_red_output_is_not_a_failure(self):
        for marker in ("FAILED", "ERROR"):
            for named, expected in (("test_demo", 0), ("test_inner", 1)):
                with self.subTest(marker=marker, named=named):
                    r = ReplayRepo(self)
                    r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                    summary = f"FAILED tests/test_calc.py::{named} - assert False"
                    r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                    r.write("python3", (
                        "#!/bin/sh\n"
                        '[ "$*" = "-I -m pytest" ] || exit 2\n'
                        "if [ -f fixed ]; then exit 0; fi\n"
                        "echo 'captured output:'\n"
                        f"echo '  {marker} tests/test_calc.py::test_inner - assert False'\n"
                        "echo 'FAILED tests/test_calc.py::test_demo - assert False'\nexit 1\n"
                    ), r.root)
                    stub = Path(r.root, "python3")
                    stub.chmod(0o755)
                    with mock.patch.object(sys, "executable", str(stub)):
                        status, out = r.replay()
                    self.assertIn("紅 退出碼 1", out)
                    self.assertIn("綠 退出碼 0", out)
                    self.assertEqual(status, expected, out)
                    if expected:
                        self.assertRegex(out, r"紅燈原因：不符.*test_inner")
                    else:
                        self.assertIn("紅燈原因：符合（test_demo）", out)
                        self.assertNotRegex(out, r"紅燈原因：.*test_inner")

    def test_unittest_single_error_progress_matches_on_replay(self):
        r = ReplayRepo(self)
        test = TEST_CALC.format(a=1, b=2, want=3).replace("calc.add", "calc.sum_pair")
        r.write("tests/test_calc.py", test, r.wt)
        summary = f"E\n  {'=' * 70}\n  ERROR: test_add (test_calc.CalcTest.test_add)"
        red = r.commit(red_message(DISCOVER, summary), r.wt)
        r.green(red, body="def sum_pair(a, b):\n    return a + b\n")
        status, out = r.replay()
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add）", out)

    def test_unittest_subpackage_import_error_matches_on_replay(self):
        r = ReplayRepo(self)
        r.write("tests/sub/__init__.py", "", r.wt)
        r.write("tests/sub/test_new.py", (
            "import unittest\nfrom sub import feature\n\n\n"
            "class NewTest(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(feature.VALUE, 3)\n"
        ), r.wt)
        summary = "ERROR: sub.test_new (unittest.loader._FailedTest.sub.test_new)"
        red = r.commit(red_message("python3 -I -m unittest discover -s tests", summary), r.wt)
        r.green(red, rel="tests/sub/feature.py", body="VALUE = 3\n")
        status, out = r.replay()
        self.assertIn(f"| {summary}", out)
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertEqual(status, 0, out)
        self.assertRegex(out, r"紅燈原因：符合（(?:sub\.)?test_new）")

    def test_pytest_setup_error_matches_on_replay(self):
        for path in ("tests/test_calc.py", "tests/unit tests/test_calc.py", "tests/unit - api/test_calc.py"):
            with self.subTest(path=path):
                r = ReplayRepo(self)
                r.write(path, "def test_demo(missing): pass\n", r.wt)
                summary = f"ERROR {path}::test_demo - ValueError"
                red = r.commit(red_message("python3 -I -m pytest", summary), r.wt)
                r.green(red, rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    f"echo '{summary}'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, 0, out)
                self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_failure_in_subdirectory_matches_on_replay(self):
        for path in ("tests/test_demo.py", "sub/tests/test_demo.py"):
            with self.subTest(path=path):
                r = ReplayRepo(self)
                r.write("sub/tests/test_demo.py", "def test_demo(): assert False\n", r.wt)
                summary = f"FAILED {path}::test_demo - assert False"
                red = r.commit(red_message("cd sub && python3 -I -m pytest", summary), r.wt)
                r.green(red, rel="sub/fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    f"echo '{summary}'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, 0, out)
                self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_dash_in_path_matches_on_replay(self):
        r = ReplayRepo(self)
        path = "tests/unit - api/test_calc.py"
        r.write(path, "def test_demo(): assert False\n", r.wt)
        summary = f"FAILED {path}::test_demo - assert False"
        red = r.commit(red_message("python3 -I -m pytest", summary), r.wt)
        r.green(red, rel="fixed", body="done\n")
        r.write("python3", (
            "#!/bin/sh\n"
            '[ "$*" = "-I -m pytest" ] || exit 2\n'
            "if [ -f fixed ]; then exit 0; fi\n"
            f"echo '{summary}'\nexit 1\n"
        ), r.root)
        stub = Path(r.root, "python3")
        stub.chmod(0o755)
        with mock.patch.object(sys, "executable", str(stub)):
            status, out = r.replay()
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_space_in_path_matches_on_replay(self):
        r = ReplayRepo(self)
        path = "tests/unit tests/test_calc.py"
        r.write(path, "def test_demo(): assert False\n", r.wt)
        summary = f"FAILED {path}::test_demo - assert False"
        red = r.commit(red_message("python3 -I -m pytest", summary), r.wt)
        r.green(red, rel="fixed", body="done\n")
        r.write("python3", (
            "#!/bin/sh\n"
            '[ "$*" = "-I -m pytest" ] || exit 2\n'
            "if [ -f fixed ]; then exit 0; fi\n"
            f"echo '{summary}'\nexit 1\n"
        ), r.root)
        stub = Path(r.root, "python3")
        stub.chmod(0o755)
        with mock.patch.object(sys, "executable", str(stub)):
            status, out = r.replay()
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_bracketed_directory_matches_on_replay(self):
        r = ReplayRepo(self)
        path = "tests/[unit]/test_calc.py"
        r.write(path, "def test_demo(): assert False\n", r.wt)
        summary = f"FAILED {path}::test_demo - assert False"
        red = r.commit(red_message("python3 -I -m pytest", summary), r.wt)
        r.green(red, rel="fixed", body="done\n")
        r.write("python3", (
            "#!/bin/sh\n"
            '[ "$*" = "-I -m pytest" ] || exit 2\n'
            "if [ -f fixed ]; then exit 0; fi\n"
            f"echo '{summary}'\nexit 1\n"
        ), r.root)
        stub = Path(r.root, "python3")
        stub.chmod(0o755)
        with mock.patch.object(sys, "executable", str(stub)):
            status, out = r.replay()
        self.assertIn("紅 退出碼 1", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_demo）", out)

    def test_pytest_parameter_id_does_not_supply_a_name(self):
        for named, quoted, expected in (("test_demo", "test_inner", 0), ("test_other", "test_demo", 1)):
            with self.subTest(named=named):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                summary = f"FAILED tests/test_calc.py::{named}[x::{quoted}] - assert False"
                r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    "echo 'FAILED tests/test_calc.py::test_demo[x::test_inner] - assert False'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, expected, out)
                if expected:
                    self.assertRegex(out, r"紅燈原因：不符.*test_other")
                else:
                    self.assertIn("紅燈原因：符合（test_demo）", out)
                    self.assertNotRegex(out, r"紅燈原因：.*test_inner")

    def test_pytest_result_after_assertion_is_the_only_name_compared(self):
        for named, quoted, expected in (("test_demo", "test_inner", 0), ("test_other", "test_demo", 1)):
            with self.subTest(named=named):
                r = ReplayRepo(self)
                r.write("tests/test_calc.py", "def test_demo(): assert False\n", r.wt)
                summary = (f"E   AssertionError: bad output: FAIL: {quoted}\n"
                           f"  FAILED tests/test_calc.py::{named} - AssertionError: bad output:")
                r.green(r.commit(red_message("python3 -I -m pytest", summary), r.wt), rel="fixed", body="done\n")
                r.write("python3", (
                    "#!/bin/sh\n"
                    '[ "$*" = "-I -m pytest" ] || exit 2\n'
                    "if [ -f fixed ]; then exit 0; fi\n"
                    "echo 'FAILED tests/test_calc.py::test_demo - assert False'\nexit 1\n"
                ), r.root)
                stub = Path(r.root, "python3")
                stub.chmod(0o755)
                with mock.patch.object(sys, "executable", str(stub)):
                    status, out = r.replay()
                self.assertIn("紅 退出碼 1", out)
                self.assertIn("綠 退出碼 0", out)
                self.assertEqual(status, expected, out)
                if expected:
                    self.assertRegex(out, r"紅燈原因：不符.*test_other")
                else:
                    self.assertIn("紅燈原因：符合（test_demo）", out)
                    self.assertNotRegex(out, r"紅燈原因：.*test_inner")

    def red_with_summary(self, r, summary):
        r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), r.wt)
        red = r.commit(red_message(DISCOVER, summary), r.wt)
        return red, r.green(red)

    def test_named_failing_test_that_appears_in_the_red_output_is_reported_as_matching(self):
        r = ReplayRepo(self)
        red, green = self.red_with_summary(r, "FAIL: test_add\n  AssertionError: 0 != 3")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")
        self.assertRegex(out, r"紅燈原因：符合.*test_add")

    def test_red_failing_for_tests_other_than_the_named_ones_is_rejected(self):
        r = ReplayRepo(self)
        red, green = self.red_with_summary(r, "FAIL: test_subtract\n  AssertionError: 0 != 3")

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：不通過")
        self.assertRegex(out, r"紅燈原因：不符.*test_subtract")

    def test_absent_result_name_is_listed_beside_the_matching_one(self):
        r = ReplayRepo(self)
        self.red_with_summary(r, "FAIL: test_add\n  FAIL: test_subtract")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add）；未出現：test_subtract", out)

    def test_name_followed_directly_by_chinese_text_is_still_matched(self):
        r = ReplayRepo(self)
        self.red_with_summary(r, "FAIL: test_add失敗：add 回傳 0")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertRegex(out, r"紅燈原因：符合（test_add）")

    def test_legacy_matching_name_without_result_line_is_rejected(self):
        r = ReplayRepo(self)
        self.red_with_summary(r, "test_add失敗：add 回傳 0")

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn("紅燈原因：不符", out)

    def test_summary_without_test_names_is_reported_as_not_compared(self):
        r = ReplayRepo(self)
        self.red_with_summary(r, "FAILED (failures=1)")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：未比對", out)


def body_message(command, summary):
    return (f"test(calc): red — add 相加（#1）\n\n{command}\n\n{summary}\n\n"
            "為何因預期原因失敗：\nadd 尚未實作\n\n對應 seam：calc.add\n")


class ReplayMessageLayoutTest(unittest.TestCase):
    def replay_with(self, command, summary):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), r.wt)
        r.green(r.commit(body_message(command, summary), r.wt))
        return r.replay()

    def test_unittest_traceback_tail_matches_on_replay(self):
        summary = (f"失敗輸出摘要：\n  AssertionError: 0 != 1\n  {'=' * 70}\n"
                   f"  FAIL: test_add (test_calc.CalcTest.test_add)\n  {'-' * 70}")
        status, out = self.replay_with(f"指令：{DISCOVER}", summary)
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add）", out)

    def test_fullwidth_punctuation_after_failure_name_replays(self):
        for suffix in ("（3 個子案例）", "，預期為 3"):
            with self.subTest(suffix=suffix):
                summary = f"失敗輸出摘要：\n  FAIL: test_add{suffix}"
                status, out = self.replay_with(f"指令：{DISCOVER}", summary)
                self.assertEqual(status, 0, out)
                self.assertIn("紅燈原因：符合（test_add）", out)

    def test_failure_name_ends_at_any_separator_when_replayed(self):
        for suffix in ("；預期為 3", "：0 != 3", ": 0 != 3", "、test_double", ", 0 != 3", "失敗"):
            with self.subTest(suffix=suffix):
                summary = f"失敗輸出摘要：\n  FAIL: test_add{suffix}"
                status, out = self.replay_with(f"指令：{DISCOVER}", summary)
                self.assertEqual(status, 0, out)
                self.assertRegex(out, r"紅燈原因：符合（test_add[）、]")

    def test_only_result_lines_identify_failed_tests(self):
        for named, quoted, expected in (("test_add", "test_inner", 0), ("test_subtract", "test_add", 1)):
            with self.subTest(named=named):
                summary = (f"失敗輸出摘要：\n  FAIL: {named} (test_calc.T.{named})\n"
                           f"  AssertionError: 'x' not found in 'FAIL: test_inner.T.{quoted}'")
                status, out = self.replay_with(f"指令：{DISCOVER}", summary)
                self.assertEqual(status, expected, out)
                if expected:
                    self.assertRegex(out, r"紅燈原因：不符.*test_subtract")
                else:
                    self.assertIn("紅燈原因：符合（test_add）", out)
                    self.assertNotRegex(out, r"紅燈原因：.*test_inner")

    def test_result_line_directly_after_assertion_text_is_judged_by_replay(self):
        for previous in ("AssertionError: 0 != 3 : output:", "E   AssertionError: 0 != 3"):
            for named, expected, reason in (("test_add", 0, r"紅燈原因：符合（test_add）"),
                                            ("test_subtract", 1, r"紅燈原因：不符.*test_subtract")):
                with self.subTest(previous=previous, named=named):
                    summary = f"失敗輸出摘要：\n  {previous}\n  FAIL: {named} (test_calc.CalcTest.{named})"
                    status, out = self.replay_with(f"指令：{DISCOVER}", summary)
                    self.assertEqual(status, expected, out)
                    self.assertRegex(out, reason)

    def test_indented_fail_in_assertion_is_not_a_replayed_failure(self):
        r = ReplayRepo(self)
        source = TEST_CALC.format(a=1, b=2, want=r"3, msg='output:\n  FAIL: test_inner'")
        r.write("tests/test_calc.py", source, r.wt)
        red = r.commit(red_message(DISCOVER, "FAIL: test_inner"), r.wt)
        r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertRegex(out, r"紅燈原因：不符.*test_inner")

    def test_fake_result_absent_from_red_output_is_rejected(self):
        summary = "失敗輸出摘要：\n  FAIL: test_subtract (test_calc.T.test_subtract)"
        status, out = self.replay_with(f"指令：{DISCOVER}", summary)
        self.assertEqual(status, 1, out)
        self.assertRegex(out, r"紅燈原因：不符.*test_subtract")

    def test_every_result_line_is_compared_when_assertions_sit_between_them(self):
        r = ReplayRepo(self)
        r.write("calc.py", "def add(a, b): return 0\ndef double(n): return 0\n", r.wt)
        r.write("tests/test_calc.py", TWO_CALC.format(double=DOUBLE), r.wt)
        summary = ("失敗輸出摘要：\n  FAIL: test_add (test_calc.CalcTest.test_add)\n  AssertionError: 0 != 3\n"
                   "  FAIL: test_double (test_calc.CalcTest.test_double)\n  AssertionError: 0 != 4")
        red = r.commit(body_message(f"指令：{DISCOVER}", summary), r.wt)
        r.green(red, body="def add(a, b): return a + b\ndef double(n): return n * 2\n")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add、test_double）", out)

    def test_result_after_separator_is_compared_when_assertion_ends_with_colon(self):
        r = ReplayRepo(self)
        r.write("calc.py", "def add(a, b): return 0\ndef double(n): return 0\n", r.wt)
        r.write("tests/test_calc.py", TWO_CALC.format(double=DOUBLE), r.wt)
        separator = "=" * 70
        summary = ("失敗輸出摘要：\n  FAIL: test_add (test_calc.CalcTest.test_add)\n"
                   f"  AssertionError: 0 != 3 : output:\n  {separator}\n"
                   "  FAIL: test_double (test_calc.CalcTest.test_double)\n  AssertionError: 0 != 4")
        red = r.commit(body_message(f"指令：{DISCOVER}", summary), r.wt)
        r.green(red, body="def add(a, b): return a + b\ndef double(n): return n * 2\n")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add、test_double）", out)

    def test_legacy_assertion_mismatch_is_not_skipped(self):
        summary = "失敗輸出摘要：\n  AssertionError: 'x' not found in 'FAIL: test_inner.T.test_inner'"
        status, out = self.replay_with(f"指令：{DISCOVER}", summary)
        self.assertEqual(status, 1, out)
        self.assertIn("紅燈原因：不符", out)

    def test_command_on_the_header_line_and_unindented_summary_are_replayed(self):
        for colon in ("：", ":"):
            with self.subTest(colon=colon):
                status, out = self.replay_with(f"指令{colon}{DISCOVER}",
                                               f"失敗輸出摘要{colon}\nFAIL: test_add\nAssertionError: 0 != 3")
                self.assertEqual(status, 0, out)
                self.assertIn("紅燈原因：符合（test_add）", out)

    def test_unindented_command_lines_are_replayed_until_the_blank_line(self):
        status, out = self.replay_with(f"指令：\n{DISCOVER}\n（在 repo 根目錄執行）", "失敗輸出摘要：FAIL: test_add")
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add）", out)

    def test_unindented_summary_naming_another_test_is_still_rejected(self):
        status, out = self.replay_with(f"指令：{DISCOVER}", "失敗輸出摘要：\nFAIL: test_subtract")
        self.assertEqual(status, 1, out)
        self.assertRegex(out, r"紅燈原因：不符.*test_subtract")

    def test_same_line_commands_keep_the_whitelist_and_shell_checks(self):
        for command, reason in ((f"{DISCOVER} && touch x", "shell 控制字元"), (f"{DISCOVER}; touch x", "shell 控制字元"),
                                (f"{DISCOVER} | tee x", "| tail"), (f"{DISCOVER} $(id)", "shell 控制字元"),
                                ("bash run.sh", "只支援"), (f"cd /tmp && {DISCOVER}", "相對目錄"),
                                (f"PATH=x {DISCOVER}", "環境變數")):
            for colon in ("：", ":"):
                with self.subTest(command=command, colon=colon):
                    status, out = self.replay_with(f"指令{colon}{command}", "失敗輸出摘要：\nFAIL: test_add")
                    self.assertEqual(status, 1, out)
                    self.assertIn("無法重跑", out)
                    self.assertIn(reason, out)

    def test_indented_section_still_ends_at_the_first_unindented_line(self):
        status, out = self.replay_with(f"指令：\n  {DISCOVER}\nbash run.sh", "失敗輸出摘要：\n  FAIL: test_add\ntest_other")
        self.assertEqual(status, 0, out)
        self.assertIn("紅燈原因：符合（test_add）", out)
        self.assertNotIn("test_other", out)

    def test_empty_command_section_does_not_borrow_the_next_section(self):
        status, out = self.replay_with(f"指令：\n失敗輸出摘要：\n{DISCOVER}", "對應 seam：x")
        self.assertEqual(status, 1, out)
        self.assertIn("無法重跑", out)


class ReplayNarrowTest(unittest.TestCase):
    def test_patterns_without_star_match_unittest_wildcards(self):
        for pattern in ("test_[i]ncrement", "test_?ncrement"):
            with self.subTest(pattern=pattern):
                r = ReplayRepo(self)
                source = TEST_CALC.format(a=1, b=2, want=3).replace("test_add", "test_increment")
                r.write("tests/test_calc.py", source, r.wt)
                red = r.commit(red_message(f"{DISCOVER} -k '{pattern}'", "FAIL: test_increment"), r.wt)
                r.green(red)

                status, out = r.replay()

                self.assertEqual(status, 0, out)
                self.assertIn("FAIL: test_increment", out)
                self.assertRegex(out, r"實跑：.*-k .*CalcTest\.test_increment")


    def test_multiple_commands_require_at_least_one_intersection(self):
        for second, expected in (("test_double", 0), ("CalcTest.test_add", 1)):
            with self.subTest(second=second):
                r = ReplayRepo(self)
                path = "tests/test_calc.py"
                r.write("calc.py", "def add(a, b): return 0\ndef double(n): return 0\n", r.wt)
                r.write(path, TWO_CALC.format(double=""), r.wt)
                r.commit("chore: 建立既有相加案例（#1）", r.wt)
                r.write(path, TWO_CALC.format(double=DOUBLE), r.wt)
                commands = f"{DISCOVER} -k test_add\n  {DISCOVER} -k {second}"
                red = r.commit(red_message(commands, f"FAIL: {second.split('.')[-1]}"), r.wt)
                if expected == 0:
                    r.green(red, body="def add(a, b): return 0\ndef double(n): return n * 2\n")
                else:
                    r.green(red)

                status, out = r.replay()

                self.assertEqual(status, expected, out)
                self.assertIn("-k test_add", out)
                self.assertIn(f"-k {second}", out)
                if expected == 0:
                    self.assertIn("沒有選到這筆改到的測試", out)
                    self.assertIn("FAIL: test_double", out)
                    self.assertIn("綠 退出碼 0", out)
                else:
                    self.assertRegex(out, r"交集.*空|沒有選到這筆改到的測試")


    def test_attached_filter_without_matches_explains_empty_intersection(self):
        r = ReplayRepo(self)
        command = f"{DISCOVER} -kNoMatch"
        r.write("tests/test_calc.py", TWO_CALC.format(double=""), r.wt)
        red = r.commit(red_message(command, "FAIL: test_add"), r.wt)
        r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(command, out)
        self.assertIn("Ran 0 tests", out)
        self.assertRegex(out, r"交集.*空|無相符|沒有相符|未命中")
        self.assertRegex(out, r"(未|沒有|無法|不)縮小")

    def test_combined_vk_preserves_replay_when_pattern_matches_only_existing_test(self):
        r = ReplayRepo(self)
        path = "tests/test_calc.py"
        r.write(path, TWO_CALC.format(double=""), r.wt)
        r.commit("chore: 建立既有相加案例（#1）", r.wt)
        command = f"{DISCOVER} -vk test_add"
        r.write(path, TWO_CALC.format(double=DOUBLE), r.wt)
        red = r.commit(red_message(command, "FAIL: test_add"), r.wt)
        r.green(red, body="def add(a, b):\n    return a + b\n\ndef double(a):\n    return a * 2\n")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn("綠 退出碼 0", out)

    def test_empty_filter_intersection_runs_original_but_cannot_pass(self):
        r = ReplayRepo(self)
        path = "tests/test_calc.py"
        r.write(path, TWO_CALC.format(double=""), r.wt)
        r.commit("chore: 建立既有相加案例（#1）", r.wt)
        command = f"{DISCOVER} -k test_add"
        r.write(path, TWO_CALC.format(double=DOUBLE), r.wt)
        red = r.commit(red_message(command, "FAIL: test_add"), r.wt)
        r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(command, out)
        self.assertIn("FAIL: test_add", out)
        self.assertIn("綠 退出碼 0", out)
        self.assertRegex(out, r"交集.*空|無相符|沒有相符|未命中")
        self.assertRegex(out, r"(未|沒有|無法|不)縮小")


    def test_class_filter_replays_every_changed_match_and_excludes_other_reds(self):
        for fixed in (True, False):
            with self.subTest(fixed=fixed):
                r = ReplayRepo(self)
                command = f"{DISCOVER} -k CalcTest."
                path = "tests/test_calc.py"
                r.write(path, TWO_CALC.format(double=""), r.wt)
                first = r.commit(red_message(command, "FAIL: test_add"), r.wt)
                extra = DOUBLE.replace("test_double", "test_zero").replace("double(2), 4", "double(0), 0")
                excluded = "\nclass Other(unittest.TestCase):\n    def test_other(self):\n        self.fail()\n"
                r.write(path, TWO_CALC.format(double=DOUBLE + extra) + excluded, r.wt)
                second = r.commit(red_message(command, "ERROR: test_double"), r.wt)
                green1 = r.green(first)
                result = "a * 2" if fixed else "4"
                green2 = r.green(second, body=f"def add(a, b):\n    return a + b\n\ndef double(a):\n    return {result}\n")

                status, out = r.replay()

                self.assertEqual(status, 0 if fixed else 1, out)
                self.assertRegex(out, rf"紅 {first[:12]}\S* 綠 {green1[:12]}\S*：通過")
                verdict = "通過" if fixed else "不通過"
                self.assertRegex(out, rf"紅 {second[:12]}\S* 綠 {green2[:12]}\S*：{verdict}")
                runs = [line for line in out.splitlines() if "實跑：" in line]
                self.assertEqual(len(runs), 2, out)
                for method in ("test_add", "test_double", "test_zero"):
                    self.assertEqual(sum(method in line for line in runs), 1, out)
                self.assertNotIn("test_other", "".join(runs))

    def test_filters_intersect_changed_tests_with_unittest_matching_rules(self):
        extra = DOUBLE.replace("test_double", "test_zero").replace("double(2), 4", "double(0), 0")
        for filters, selected in (
            ("-k test_add -k test_double", {"test_double"}),
            ("-ktest_add -ktest_double", {"test_double"}),
            ("-k test_add -ktest_double", {"test_double"}),
            ("-k '*.CalcTest.test_[ad]*'", {"test_double"}),
            ("-k test_calc.CalcTest.", {"test_double", "test_zero"}),
        ):
            with self.subTest(filters=filters):
                r = ReplayRepo(self)
                command = f"{DISCOVER} {filters}"
                path = "tests/test_calc.py"
                r.write(path, TWO_CALC.format(double=""), r.wt)
                first = r.commit(red_message(command, "FAIL: test_add"), r.wt)
                r.write(path, TWO_CALC.format(double=DOUBLE + extra), r.wt)
                second = r.commit(red_message(command, "ERROR: test_double"), r.wt)
                r.green(first)
                r.green(second, body="def add(a, b):\n    return a + b\n\ndef double(a):\n    return a * 2\n")

                status, out = r.replay()

                self.assertEqual(status, 0, out)
                runs = [line for line in out.splitlines() if "實跑：" in line]
                self.assertEqual(len(runs), 2, out)
                for line, expected in zip(runs, ({"test_add"}, selected)):
                    methods = {name for name in ("test_add", "test_double", "test_zero") if name in line}
                    self.assertEqual(methods, expected, line)


    def test_other_author_removing_restored_test_invalidates_earlier_retraction(self):
        r = ReplayRepo(self)
        path = "tests/test_calc.py"
        original = TWO_CALC.format(double=DOUBLE)
        removed = TWO_CALC.format(double="")
        r.write(path, removed, r.wt)
        add = r.commit(red_message(FULL_SUITE, "FAIL: test_add"), r.wt)
        r.write(path, original, r.wt)
        double = r.commit(red_message(FULL_SUITE, "ERROR: test_double"), r.wt)
        r.write(path, removed, r.wt)
        r.commit("test(calc): premise — 撤回倍增案例（#1）\n\n原因：暫停倍增需求。", r.wt)
        r.write(path, original, r.wt)
        r.commit("test(calc): premise — 恢復倍增案例（#1）\n\n原因：確認保留倍增需求。", r.wt)
        r.write(path, removed, r.wt)
        r.git("commit", "-qam", "chore(calc): 整理案例（#1）",
              "--author=other <other@users.noreply.github.com>", cwd=r.wt)
        green = r.green(add, double, body="def add(a, b):\n    return a + b\n\ndef double(a):\n    return a * 2\n")

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertNotIn("已由 premise 撤回", out)
        self.assertRegex(out, rf"紅 {double[:12]}\S* 綠 {green[:12]}\S*：不通過")
        self.assertRegex(out, rf"紅 {add[:12]}\S* 綠 {green[:12]}\S*：通過")

    def test_earlier_retraction_does_not_cover_a_later_removal_that_is_not_a_writer_premise(self):
        other = "--author=other <other@users.noreply.github.com>"
        renamed = DOUBLE.replace("test_double", "test_twice")
        for name, final, message, author in (
            ("other_premise", "", "test(calc): premise — 刪除倍增案例（#1）\n\n原因：暫停倍增需求。", (other,)),
            ("other_rename", renamed, "chore(calc): 整理案例（#1）", (other,)),
            ("writer_ordinary", "", "chore(calc): 整理案例（#1）", ()),
        ):
            with self.subTest(name=name):
                r = ReplayRepo(self)
                path = "tests/test_calc.py"
                original = TWO_CALC.format(double=DOUBLE)
                removed = TWO_CALC.format(double="")
                r.write(path, removed, r.wt)
                add = r.commit(red_message(FULL_SUITE, "FAIL: test_add"), r.wt)
                r.write(path, original, r.wt)
                double = r.commit(red_message(FULL_SUITE, "ERROR: test_double"), r.wt)
                r.write(path, removed, r.wt)
                r.commit("test(calc): premise — 撤回倍增案例（#1）\n\n原因：暫停倍增需求。", r.wt)
                r.write(path, original, r.wt)
                r.commit("test(calc): premise — 恢復倍增案例（#1）\n\n原因：確認保留倍增需求。", r.wt)
                r.write(path, TWO_CALC.format(double=final), r.wt)
                r.git("commit", "-qam", message, *author, cwd=r.wt)
                green = r.green(add, double,
                                body="def add(a, b):\n    return a + b\n\ndef double(a):\n    return a * 2\n")

                status, out = r.replay()

                self.assertEqual(status, 1, out)
                self.assertNotIn("已由 premise 撤回", out)
                self.assertRegex(out, rf"紅 {double[:12]}\S* 綠 {green[:12]}\S*：不通過")
                self.assertRegex(out, rf"紅 {add[:12]}\S* 綠 {green[:12]}\S*：通過")

    def test_premise_retraction_requires_the_red_writer_and_a_surviving_pair(self):
        for rename, writer, remaining, broken in (
            (True, True, True, False),
            (False, True, True, False),
            (True, False, True, False),
            (False, True, False, False),
            (True, True, True, True),
        ):
            with self.subTest(rename=rename, writer=writer, remaining=remaining, broken=broken):
                r = ReplayRepo(self)
                path = "tests/test_calc.py"
                r.write(path, TWO_CALC.format(double=""), r.wt)
                first = r.commit(red_message(FULL_SUITE, "FAIL: test_add"), r.wt)
                revised = TEST_CALC.format(a=0, b=0, want=0)
                if rename:
                    revised = revised.replace("test_add", "test_zero")
                else:
                    revised = revised.split("    def test_add")[0] + "    pass\n"
                r.write(path, revised, r.wt)
                premise = "test(calc): premise — 撤回相加案例（#1）\n\n原因：取消相加需求。"
                if writer:
                    change = r.commit(premise, r.wt)
                else:
                    r.git("commit", "-qam", premise, "--author=other <other@users.noreply.github.com>", cwd=r.wt)
                    change = r.git("rev-parse", "HEAD", cwd=r.wt)
                reds = [first]
                if remaining:
                    r.write(path, revised + DOUBLE, r.wt)
                    reds.append(r.commit(red_message(FULL_SUITE, "ERROR: test_double"), r.wt))
                result = "a" if broken else "a * 2"
                green = r.green(*reds, body=f"def add(a, b):\n    return a + b\n\ndef double(a):\n    return {result}\n")

                status, out = r.replay()

                self.assertEqual(status, 0 if writer and remaining and not broken else 1, out)
                if writer:
                    self.assertIn("已由 premise 撤回", out)
                    self.assertIn(change[:7], out)
                else:
                    self.assertNotIn("已由 premise 撤回", out)
                if remaining:
                    verdict = "不通過" if broken else "通過"
                    self.assertRegex(out, rf"紅 {reds[1][:12]}\S* 綠 {green[:12]}\S*：{verdict}")

    def test_writer_premise_does_not_retract_a_test_that_another_account_removes_in_an_ordinary_commit(self):
        builder = ("-c", "user.name=other", "-c", "user.email=other@users.noreply.github.com")
        for rename in (True, False):
            with self.subTest(rename=rename):
                r = ReplayRepo(self)
                path = "tests/test_calc.py"
                r.write(path, TWO_CALC.format(double=""), r.wt)
                red_add = r.commit(red_message(FULL_SUITE, "FAIL: test_add"), r.wt)
                r.write(path, TWO_CALC.format(double=DOUBLE), r.wt)
                red_double = r.commit(red_message(FULL_SUITE, "ERROR: test_double"), r.wt)
                renamed = TWO_CALC.replace("test_add", "test_zero")
                r.write(path, renamed.format(double=DOUBLE), r.wt)
                premise = r.commit("test(calc): premise — 改名相加案例（#1）\n\n原因：相加案例改由零值名稱追蹤。", r.wt)
                red_sub = r.red(f"cd sub && {DISCOVER}", rel="sub/tests/test_calc.py")

                dropped = DOUBLE.replace("test_double", "test_twice") if rename else ""
                r.write(path, renamed.format(double=dropped), r.wt)
                r.git("add", "-A", cwd=r.wt)
                r.git(*builder, "commit", "-q", "-m", "chore(calc): 整理案例（#1）", cwd=r.wt)
                r.write("calc.py", "def add(a, b):\n    return a + b\n\ndef double(a):\n    return a * 2\n", r.wt)
                r.write("sub/calc.py", "def add(a, b):\n    return a + b\n", r.wt)
                r.git("add", "-A", cwd=r.wt)
                r.git(*builder, "commit", "-q", "-m", green_message(red_add, red_double, red_sub), cwd=r.wt)
                green = r.git("rev-parse", "HEAD", cwd=r.wt)

                status, out = r.replay()

                self.assertEqual(status, 1, out)
                self.assertIn("已由 premise 撤回", out)
                self.assertIn(premise[:7], out)
                self.assertRegex(out, rf"紅 {red_double[:12]}\S* 綠 {green[:12]}\S*：不通過")
                self.assertRegex(out, rf"紅 {red_sub[:12]}\S* 綠 {green[:12]}\S*：通過")

    def test_full_suite_red_is_replayed_on_its_own_tests_so_interleaved_reds_do_not_block_earlier_greens(self):
        r = ReplayRepo(self)
        r.write("calc.py", "def add(a, b):\n    return 0\n\n\ndef double(a):\n    return 0\n", r.wt)
        r.commit("chore: double 佔位（#1）", r.wt)
        r.write("tests/test_calc.py", TWO_CALC.format(double=""), r.wt)
        red1 = r.commit(red_message(FULL_SUITE), r.wt)
        r.write("tests/test_calc.py", TWO_CALC.format(double=DOUBLE), r.wt)
        red2 = r.commit(red_message(FULL_SUITE), r.wt)
        green1 = r.green(red1, body="def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return 0\n")
        green2 = r.green(red2, body="def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return a * 2\n")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        for red, green in ((red1, green1), (red2, green2)):
            self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")
        self.assertRegex(out, r"實跑：.*-p test_calc\.py -k '\*\.CalcTest\.test_add'")
        self.assertRegex(out, r"實跑：.*-p test_calc\.py -k '\*\.CalcTest\.test_double'")


class ReplayHeadTest(unittest.TestCase):
    def test_branch_moved_away_from_the_reviewed_head_is_refused_before_any_snapshot(self):
        r = ReplayRepo(self)
        red = r.red()
        reviewed = r.green(red)
        r.write("README.md", "x\n", r.wt)
        r.commit("docs: 說明（#1）", r.wt)
        before = r.state()

        status, out = r.replay("--head", reviewed)

        self.assertEqual(status, 1, out)
        self.assertIn("已不是審查對象", out)
        self.assertNotIn("紅 退出碼", out)
        self.assertEqual(os.listdir(r.box), [])
        self.assertEqual(r.state(), before)

    def test_branch_at_the_reviewed_head_is_replayed(self):
        r = ReplayRepo(self)
        red = r.red()
        reviewed = r.green(red)

        status, out = r.replay("--head", reviewed)

        self.assertEqual(status, 0, out)
        self.assertIn(f"目標提交：{reviewed}", out)


class ReplayRelativeWorktreeTest(unittest.TestCase):
    def test_relative_worktree_is_replayed_without_clone_failure(self):
        r = ReplayRepo(self)
        red = r.red()
        green = r.green(red)

        with contextlib.chdir(r.root):
            status, out = accept(["--replay", "--worktree", os.path.basename(r.wt), "--branch", "topic",
                                  "--base", "base", "--box", r.box])

        self.assertEqual(status, 0, out)
        self.assertNotIn("git clone 失敗", out)
        self.assertRegex(out, rf"紅 {red[:12]}\S* 綠 {green[:12]}\S*：通過")
        self.assertEqual(os.listdir(r.box), [])


if __name__ == "__main__":
    unittest.main()
