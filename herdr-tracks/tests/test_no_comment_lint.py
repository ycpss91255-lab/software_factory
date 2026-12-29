import json
from _snapshot_gh import snapshot_reply
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import _paths  # noqa: F401
import no_comment_lint  # noqa: E402
import policy  # noqa: E402
import pr_gates  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402


def new_file(path, text):
    lines = text.splitlines()
    head = f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n"
    return head + "".join("+" + ln + "\n" for ln in lines)


def run(path, text):
    return no_comment_lint.check_diff(new_file(path, text), {path: text}.get)


def kinds(found):
    return sorted((v["line"], v["kind"]) for v in found)


class PythonCommentTest(unittest.TestCase):
    def test_added_hash_comment_fails(self):
        self.assertEqual(kinds(run("a.py", "x = 1\n# 設定 x\ny = 2\n")), [(2, "comment")])

    def test_hash_inside_string_is_not_a_comment(self):
        self.assertEqual(run("a.py", 'x = "# 不是註解"\ny = f"{x}#"\n'), [])

    def test_modified_line_with_comment_fails_but_context_comment_does_not(self):
        text = "import os\n# 舊的說明\nx = 1  # 新說明\n"
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n"
                " import os\n # 舊的說明\n-x = 0\n+x = 1  # 新說明\n")
        self.assertEqual(kinds(no_comment_lint.check_diff(diff, {"a.py": text}.get)), [(3, "comment")])

    def test_deleted_comment_is_not_a_violation(self):
        text = "x = 1\n"
        diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,1 @@\n-# 說明\n x = 1\n"
        self.assertEqual(no_comment_lint.check_diff(diff, {"a.py": text}.get), [])

    def test_shebang_and_encoding_are_allowed(self):
        self.assertEqual(run("a.py", "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nx = 1\n"), [])

    def test_shebang_below_first_line_fails(self):
        self.assertEqual(kinds(run("a.py", "x = 1\n#!/usr/bin/env python3\n")), [(2, "comment")])

    def test_tool_markers_are_allowed(self):
        text = ("import a  # noqa\nimport b  # noqa: E402\nimport c  # noqa: E402, F401\n"
                "d = 1  # type: ignore\ne = 1  # type: ignore[attr-defined]\n"
                "if d:  # pragma: no cover\n    pass\nf = 1  # noqa: E402  # type: ignore\n"
                "g = 1  # env: linux, wsl\nh = 1  # env: python>=3.11\n")
        self.assertEqual(run("a.py", text), [])

    def test_non_python_files_are_ignored(self):
        self.assertEqual(run("README.md", "# 標題\n"), [])

    def test_unreadable_python_file_fails_closed(self):
        diff = new_file("a.py", "x = 1\n")
        self.assertEqual(kinds(no_comment_lint.check_diff(diff, {}.get)), [(0, "unreadable")])


class PythonDocstringTest(unittest.TestCase):
    def test_function_and_class_docstrings_fail(self):
        text = 'def f():\n    """說明 f。"""\n    return 1\n\n\nclass C:\n    "說明 C"\n'
        self.assertEqual(kinds(run("a.py", text)), [(2, "docstring"), (7, "docstring")])

    def test_module_docstring_spanning_lines_fails_once(self):
        self.assertEqual(kinds(run("a.py", '"""模組說明\n\n第二段。\n"""\nx = 1\n')), [(1, "docstring")])

    def test_bare_string_statement_fails(self):
        self.assertEqual(kinds(run("a.py", 'x = 1\nf"說明 {x}"\n')), [(2, "docstring")])

    def test_string_values_and_arguments_pass(self):
        text = 'x = """多行\n值"""\nprint(\n    "參數",\n)\n'
        self.assertEqual(run("a.py", text), [])

    def test_unparsable_python_fails_closed(self):
        self.assertEqual(kinds(run("a.py", "def f(:\n")), [(1, "unparsable")])


class BypassTest(unittest.TestCase):
    def test_docstring_fails(self):
        self.assertEqual(kinds(run("a.py", 'def f():\n    """回傳 1。"""\n    return 1\n')), [(2, "docstring")])

    def test_trailing_comment_fails(self):
        self.assertEqual(kinds(run("a.py", "x = 1  # 預設值\n")), [(1, "comment")])

    def test_allowed_prefix_smuggling_fails(self):
        for marker in ("# noqa: E402 載入 handoff", "# noqa 說明", "# type: ignore 因為型別",
                       "# pragma: no cover 測不到", "# env: linux 只在這裡跑", "# env: 讀設定檔",
                       "# noqa: E402  # 說明"):
            with self.subTest(marker=marker):
                self.assertEqual(kinds(run("a.py", f"x = 1  {marker}\n")), [(1, "comment")])

    def test_encoding_lookalike_fails(self):
        self.assertEqual(kinds(run("a.py", "# 這段 coding: utf-8 處理\nx = 1\n")), [(1, "comment")])


class ShellTest(unittest.TestCase):
    def test_line_and_trailing_comments_fail(self):
        text = "#!/usr/bin/env bash\n# 安裝\nset -e  # 出錯就停\necho ok\n"
        self.assertEqual(kinds(run("a.sh", text)), [(2, "comment"), (3, "comment")])

    def test_hash_that_is_not_a_comment_passes(self):
        text = ("echo \"# 不是\" '# 也不是' a#b $# ${#x} ${x#y} \\#z\n"
                "cat <<EOF\n# heredoc 內容\nEOF\n"
                "cat <<-'END'\n\t# 內容\n\tEND\n"
                "echo $(echo '#')\n")
        self.assertEqual(run("a.sh", text), [])

    def test_quote_spanning_lines_is_not_a_comment(self):
        self.assertEqual(run("a.sh", "msg='第一行\n# 第二行'\necho \"$msg\"\n"), [])

    def test_shellcheck_and_env_markers_pass(self):
        text = ("# shellcheck disable=SC2034,SC2154\nx=1\n# shellcheck source=lib.sh shell=bash\n"
                "y=2  # env: linux\n")
        self.assertEqual(run("a.sh", text), [])

    def test_shellcheck_smuggling_fails(self):
        self.assertEqual(kinds(run("a.sh", "# shellcheck disable=SC2034 因為沒用到\nx=1\n")), [(1, "comment")])

    def test_colon_noop_comment_fails(self):
        text = "x=1\n: '說明 x'\n: <<'NOTE'\n說明\nNOTE\n: \"${y:=1}\"\n"
        self.assertEqual(kinds(run("a.sh", text)), [(2, "comment"), (3, "comment")])

    def test_shebang_detects_extensionless_script(self):
        self.assertEqual(kinds(run("bin/tool", "#!/bin/sh\n# 說明\n")), [(2, "comment")])
        self.assertEqual(kinds(run("bin/tool", "#!/usr/bin/env python3\n# 說明\n")), [(2, "comment")])
        self.assertEqual(run("Makefile", "# 說明\n"), [])


class CliTest(unittest.TestCase):
    GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates", "no_comment_lint.py")

    def repo(self):
        d = _paths.tmpdir()

        def git(*a):
            return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                                  capture_output=True, text=True, check=True).stdout.strip()

        def put(name, text):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
            git("add", name)
            git("commit", "-q", "-m", "x")
            return git("rev-parse", "HEAD")
        git("init", "-q")
        return d, put

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", self.GATE, *args], capture_output=True, text=True)

    def test_range_with_new_comment_exits_1_and_names_the_line(self):
        d, put = self.repo()
        base = put("a.py", "# 舊說明\nx = 1\n")
        put("a.py", "# 舊說明\nx = 1\ny = 2  # 新說明\n")
        p = self.cli("--repo", d, "--range", base + "..HEAD")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a.py:3", p.stdout)
        self.assertNotIn("a.py:1", p.stdout)

    def test_range_without_new_comments_exits_0(self):
        d, put = self.repo()
        base = put("a.py", "# 舊說明\nx = 1\n")
        put("a.py", "x = 2\n")
        p = self.cli("--repo", d, "--range", base + "..HEAD")
        self.assertEqual((p.returncode, p.stderr), (0, ""))

    def test_range_finds_comment_in_a_git_quoted_path(self):
        d, put = self.repo()
        base = put("a.py", "x = 1\n")
        put("lib\tname.py", "y = 2  # 新說明\n")
        p = self.cli("--repo", d, "--range", base + "..HEAD")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("lib\tname.py:1", p.stdout)

    def test_missing_range_exits_2_with_usage(self):
        p = self.cli()
        self.assertEqual(p.returncode, 2)
        self.assertIn("--range", p.stdout + p.stderr)


class AllModeTest(unittest.TestCase):
    repo = CliTest.repo
    cli = CliTest.cli
    GATE = CliTest.GATE

    def test_all_scans_untouched_files_too(self):
        d, put = self.repo()
        put("a.py", "# 舊說明\nx = 1\n")
        put("b.py", "y = 2\n")
        p = self.cli("--repo", d, "--all")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a.py:1", p.stdout)

    def test_all_on_clean_repo_with_allowed_markers_exits_0(self):
        d, put = self.repo()
        put("a.py", "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nimport os  # noqa: F401\n")
        put("t.sh", "#!/bin/sh\n# shellcheck disable=SC2034\nx=1\necho \"$#\"\n")
        p = self.cli("--repo", d, "--all")
        self.assertEqual((p.returncode, p.stderr), (0, ""))

    def test_all_fails_on_residual_docstring(self):
        d, put = self.repo()
        put("a.py", 'def f():\n    """說明。"""\n    return 1\n')
        p = self.cli("--repo", d, "--all")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a.py:2 [docstring]", p.stdout)

    def test_all_fails_on_trailing_comment(self):
        d, put = self.repo()
        put("a.py", "x = 1  # 說明\n")
        put("t.sh", "#!/bin/sh\necho ok  # 說明\n")
        p = self.cli("--repo", d, "--all")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a.py:1 [comment]", p.stdout)
        self.assertIn("t.sh:2 [comment]", p.stdout)

    def test_all_fails_on_allowed_marker_carrying_text(self):
        d, put = self.repo()
        put("a.py", "import os  # noqa: F401 載入 os\n")
        put("t.sh", "#!/bin/sh\nx=1  # shellcheck disable=SC2034 不用的變數\n")
        p = self.cli("--repo", d, "--all")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a.py:1 [comment]", p.stdout)
        self.assertIn("t.sh:2 [comment]", p.stdout)

    def test_all_with_rev_scans_that_revision(self):
        d, put = self.repo()
        before = put("a.py", "# 舊說明\nx = 1\n")
        put("a.py", "x = 1\n")
        self.assertEqual(self.cli("--repo", d, "--all", "--rev", before).returncode, 1)
        self.assertEqual(self.cli("--repo", d, "--all").returncode, 0)

    def test_all_with_bad_rev_exits_2(self):
        d, put = self.repo()
        put("a.py", "x = 1\n")
        self.assertEqual(self.cli("--repo", d, "--all", "--rev", "no-such-rev").returncode, 2)

    def test_range_and_all_together_exit_2(self):
        d, put = self.repo()
        base = put("a.py", "x = 1\n")
        self.assertEqual(self.cli("--repo", d, "--all", "--range", base + "..HEAD").returncode, 2)


class RepoAllModeTest(unittest.TestCase):
    cli = CliTest.cli
    GATE = CliTest.GATE

    def test_repo_itself_has_no_functional_comments(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        p = self.cli("--repo", repo, "--all")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class PrGateTest(unittest.TestCase):
    def snap(self, **kw):
        return dict({"title": "T", "body": "B", "commits": [], "files": [], "comments": []}, **kw)

    def gate(self, pr):
        found = [r for r in pr_gates.evaluate(pr) if r["name"] == "no_functional_comments"]
        self.assertEqual(len(found), 1, "pr_gates.evaluate 沒有 no_functional_comments 閘門")
        return found[0]

    def test_snapshot_with_new_comment_fails_the_gate(self):
        text = 'def f():\n    """說明。"""\n    return 1  # 回傳\n'
        pr = self.snap(diff=new_file("a.py", text), sources={"a.py": text})
        r = self.gate(pr)
        self.assertEqual((r["level"], r["status"]), ("gate", "fail"))
        self.assertIn("a.py:2", r["detail"])
        self.assertIn("a.py:3", r["detail"])
        self.assertEqual(pr_gates.exit_code(pr_gates.evaluate(pr)), 1)

    def test_snapshot_with_only_allowed_markers_passes(self):
        text = "#!/usr/bin/env python3\nimport a  # noqa: F401\n"
        r = self.gate(self.snap(diff=new_file("a.py", text), sources={"a.py": text}))
        self.assertEqual(r["status"], "pass")

    def test_missing_source_for_changed_python_file_fails(self):
        r = self.gate(self.snap(diff=new_file("a.py", "x = 1\n"), sources={}))
        self.assertEqual(r["status"], "fail")

    def test_missing_source_for_changed_extensionless_script_fails(self):
        r = self.gate(self.snap(diff=new_file("bin/tool", "#!/bin/sh\necho ok  # 說明\n"), sources={}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("bin/tool", r["detail"])

    def test_snapshot_without_diff_is_skipped(self):
        self.assertEqual(self.gate(self.snap())["status"], "skip")


PY_SRC = 'def f():\n    """說明。"""\n    return 1\n'
SH_SRC = "#!/bin/sh\necho ok\n"
PR_DIFF = (new_file("a.py", PY_SRC) + new_file("bin/tool", SH_SRC) + new_file("README.md", "# 標題\n")
           + "diff --git a/old.py b/old.py\ndeleted file mode 100644\n--- a/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-# 舊\n")


class FakeGh:
    def __init__(self, missing=()):
        self.calls, self.missing = [], set(missing)

    def gh(self, *a):
        self.calls.append(a)
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": "c1"}, {"oid": "c2"}]})
        if a[:2] == ("pr", "diff"):
            return PR_DIFF
        if a[:1] == ("api",) and "contents/" in a[-1]:
            path = a[-1].split("contents/", 1)[1].split("?", 1)[0]
            if path in self.missing:
                raise lead_io.GhError("not found")
            return {"a.py": PY_SRC, "bin/tool": SH_SRC}[path]
        return json.dumps({"commit": {"message": "feat(x): y（#1）"}, "files": []})


class SnapshotSourcesTest(unittest.TestCase):
    def test_snapshot_carries_diff_and_head_sources_of_code_files(self):
        g = FakeGh()
        snap = lead_run.fetch_snapshot(g, "o/r", 12)
        self.assertEqual(snap.get("diff"), PR_DIFF)
        self.assertEqual(snap["sources"], {"a.py": PY_SRC, "bin/tool": SH_SRC})
        fetched = [a[-1] for a in g.calls if a[:1] == ("api",) and "contents/" in a[-1]]
        self.assertEqual(sorted(fetched), ["repos/o/r/contents/a.py?ref=c2", "repos/o/r/contents/bin/tool?ref=c2"])
        r = [x for x in pr_gates.evaluate(snap) if x["name"] == "no_functional_comments"]
        self.assertEqual([x["status"] for x in r], ["fail"])
        self.assertIn("a.py:2", r[0]["detail"])

    def test_unfetchable_source_makes_the_gate_fail_closed(self):
        snap = lead_run.fetch_snapshot(FakeGh(missing={"a.py"}), "o/r", 12)
        self.assertEqual(snap.get("sources"), {"bin/tool": SH_SRC})
        r = [x for x in pr_gates.evaluate(snap) if x["name"] == "no_functional_comments"]
        self.assertEqual([x["status"] for x in r], ["fail"])
        self.assertIn("unreadable", r[0]["detail"])


class LeadTaskTextTest(unittest.TestCase):
    def test_builder_rules_carry_the_no_comment_rule(self):
        r, _, _ = tlr.make(_paths.tmpdir())
        text = r.build_task()
        self.assertTrue("功能說明註解" in text and "no_functional_comments" in text, "builder 任務缺無註解規則")

    def test_standards_review_runs_the_no_comment_gate(self):
        r, _, _ = tlr.make(_paths.tmpdir())
        duty = r.review_task("standards", 5).split("面向「Standards」", 1)[-1]
        self.assertIn("no_comment_lint.py --range", duty)
        self.assertNotIn("no_comment_lint.py --range", r.review_task("spec", 5).split("面向「Spec」", 1)[-1])

    def test_policy_lets_agent_roles_run_the_gate(self):
        ctx = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
        cmd = "python3 -I /s/herdr-tracks/gates/no_comment_lint.py --repo . --range origin/agent..HEAD"
        for role in ("builder", "lead", "tester", "reviewer"):
            with self.subTest(role=role):
                self.assertEqual(policy.decide_command(policy.load(), role, cmd, ctx, ctx["worktree"])[0], "allow")


if __name__ == "__main__":
    unittest.main()
