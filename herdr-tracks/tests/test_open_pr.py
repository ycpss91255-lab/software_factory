import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stdout

import _paths
import open_pr  # noqa: E402

REPO = "owner-lab-01/software_factory_x"
BRANCH = "feat/395-session-message-verify"
PR_URL = f"https://github.com/{REPO}/pull/577"
OLD_URL = f"https://github.com/{REPO}/pull/570"
TOKEN = "fake-token-for-tests"
TITLE = "驗證 session message 的收件來源與狀態（#395）"
GOOD_BODY = """Closes #395

## 事件
依 lead-789c8d501f4b725d 與 coordinator-789c8d501f 驗證 session message 的收件來源。

## Commit 對照表
| 行為 | 紅 | 綠 | 整理 |
|---|---|---|---|
| 收件來源 | {red} | {green} | |

## Test seams
- `session_message.main`｜抓得到：來源｜抓不到：真實 herdr

## 未涵蓋
無外部呼叫。

## 檢查結果
全部測試通過。
"""
RED_MESSAGE = """test(source): red — {behavior}（#395）

指令：
  python3 -I -m unittest discover -s tests -p test_source.py

失敗輸出摘要：
  FAIL: test_source

為何因預期原因失敗：
  尚未實作

對應 seam：source.py
"""
GREEN_MESSAGE = """feat(source): 驗證來源（#395）

指令：
  python3 -I -m unittest discover -s tests -p test_source.py

通過輸出：
  OK

Red: {red}
"""


class FakeGh:
    def __init__(self, branch=BRANCH, origin_head="origin/agent", existing=(), create_rc=0):
        self.branch, self.origin_head, self.existing, self.create_rc = branch, origin_head, list(existing), create_rc
        self.calls = []

    def __call__(self, argv, env=None):
        self.calls.append((list(argv), dict(env or {})))
        a = list(argv)
        if a[0] == "git" and a[3:] == ["symbolic-ref", "--short", "-q", "HEAD"]:
            return (0, self.branch + "\n", "") if self.branch else (1, "", "")
        if a[0] == "git" and a[3:] == ["symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD"]:
            return (0, self.origin_head + "\n", "") if self.origin_head else (1, "", "")
        if a[0] == "git":
            p = subprocess.run(a, env=env, text=True, capture_output=True)
            return p.returncode, p.stdout, p.stderr
        if a[:3] == ["gh", "pr", "list"]:
            return 0, json.dumps([{"url": u} for u in self.existing]), ""
        if a[:3] == ["gh", "issue", "view"]:
            return 0, json.dumps({"labels": []}), ""
        if a[:3] == ["gh", "pr", "create"]:
            return (0, "Creating pull request\n" + PR_URL + "\n", "") if self.create_rc == 0 else (1, "", "HTTP 422")
        return 1, "", "unexpected"

    def creates(self):
        return [c for c in self.calls if c[0][:3] == ["gh", "pr", "create"]]


class Base(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.wt, *args], text=True).strip()

    def commit(self, path, message):
        self.write(os.path.join(self.wt, path), "pass\n")
        self.git("add", path)
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.wt = os.path.join(self.tmp, "p_ws", ".worktree", "feat-395-session-message-verify")
        os.makedirs(self.wt)
        self.git("init", "-q", "-b", BRANCH)
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("remote", "add", "origin", f"https://github.com/{REPO}.git")
        self.base = self.commit("README.md", "docs: 起點（#395）")
        for base in ("agent", "milestone/v2.0.0"):
            self.git("update-ref", "refs/remotes/origin/" + base, self.base)
        self.red = self.commit("test_source.py", RED_MESSAGE.format(behavior="驗證來源"))
        self.green = self.commit("source.py", GREEN_MESSAGE.format(red=self.red))
        self.description = GOOD_BODY.format(red=self.red[:8], green=self.green[:8])
        self.title = self.write("i395-title.txt", TITLE + "\n")
        self.body = self.write("i395-codex-builder.0123456789abcdef.comment.md", self.description)
        self.cfg = self.write("config.toml", f'[forge]\nhost = "github.com"\nrepo = "{REPO}"\n'
                                             '[workspace]\ndefault_branch = "agent"\n')
        self.env = {"GH_TOKEN": TOKEN, "PATH": "/usr/bin"}

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def argv(self, **kw):
        v = {"config": self.cfg, "worktree": self.wt, "title_file": self.title, "body_file": self.body}
        v.update(kw)
        return ["--config", v["config"], "--worktree", v["worktree"], "--title-file", v["title_file"],
                "--body-file", v["body_file"]]

    def run_main(self, argv, gh, env=None):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = open_pr.main(argv, run=gh, environ=self.env if env is None else env)
        lines = out.getvalue().splitlines()
        return rc, (json.loads(lines[0]) if lines else None), lines


class LocalPrecheckTest(Base):
    def rejected(self, description):
        gh = FakeGh()
        rc, result, _ = self.run_main(self.argv(body_file=self.write("check.md", description)), gh)
        self.assertNotEqual(rc, 0, result)
        self.assertEqual(gh.creates(), [])
        return result["reason"]

    def test_suggests_prefixes_for_bare_decision_id(self):
        body = self.description.replace("lead-789c8d501f4b725d 與 coordinator-789c8d501f", "決定 789c8d501f")
        reason = self.rejected(body)
        self.assertIn("789c8d501f", reason)
        self.assertIn("coordinator-", reason)
        self.assertIn("lead-", reason)

    def test_suggests_prefixes_for_bare_numeric_decision_id(self):
        body = self.description.replace("lead-789c8d501f4b725d 與 coordinator-789c8d501f", "決定 1234567890")
        reason = self.rejected(body)
        self.assertIn("1234567890", reason)
        self.assertIn("coordinator-", reason)
        self.assertIn("lead-", reason)

    def test_suggests_prefixes_for_bare_alphabetic_decision_id(self):
        body = self.description.replace("lead-789c8d501f4b725d 與 coordinator-789c8d501f", "決定 abcdefabcd")
        reason = self.rejected(body)
        self.assertIn("abcdefabcd", reason)
        self.assertIn("coordinator-", reason)
        self.assertIn("lead-", reason)

    def test_suggests_prefixes_for_bare_alphabetic_lead_decision_id(self):
        body = self.description.replace("lead-789c8d501f4b725d 與 coordinator-789c8d501f", "決定 abcdefabcdefabcd")
        reason = self.rejected(body)
        self.assertIn("abcdefabcdefabcd", reason)
        self.assertIn("coordinator-", reason)
        self.assertIn("lead-", reason)

    def test_suggests_prefixes_for_bare_lead_decision_ids_containing_digits(self):
        for decision in ("1234567890123456", "789c8d501f4b725d"):
            with self.subTest(decision=decision):
                reason = self.rejected(self.description + f"\n依決定 {decision}\n")
                self.assertIn(decision, reason)
                self.assertIn("coordinator-", reason)
                self.assertIn("lead-", reason)

    def test_lists_bare_decision_id_without_branch_sha(self):
        for decision, length in (("789c8d501f", 10), ("789c8d501f4b725d", 16)):
            with self.subTest(decision=decision):
                sha = self.red[:length]
                reason = self.rejected(self.description + f"\n依決定 {sha} 與決定 {decision} 修正\n")
                self.assertIn(decision, reason)
                self.assertNotIn(sha, reason)

    def test_rejects_sha_from_base_history(self):
        reason = self.rejected(self.description + f"\n參照 {self.base}\n")
        self.assertIn(self.base, reason)

    def test_lists_all_local_errors_before_creation(self):
        orphan = self.commit("test_extra.py", RED_MESSAGE.format(behavior="其他來源"))
        body = self.description.replace(self.green[:8], self.base)
        reason = self.rejected(body + f"\n補充測試 {orphan}\n")
        for token in (self.base, self.green[:7], orphan[:7]):
            self.assertIn(token, reason)
        self.assertIn("對照表", reason)
        self.assertIn("綠", reason)

    def test_rejects_missing_table_commit(self):
        reason = self.rejected(self.description.replace(self.green[:8], ""))
        self.assertIn(self.green[:7], reason)

    def test_rejects_unpaired_red_even_when_listed(self):
        orphan = self.commit("test_extra.py", RED_MESSAGE.format(behavior="其他來源"))
        reason = self.rejected(self.description.replace("## Test seams", f"| 其他 | {orphan} | | |\n\n## Test seams"))
        self.assertIn(orphan[:7], reason)

    def test_lists_missing_section_together_with_foreign_sha(self):
        body = self.description.replace("## 檢查結果\n全部測試通過。\n", "")
        reason = self.rejected(body + f"\n參照 {self.base}\n")
        self.assertIn("檢查結果", reason)
        self.assertIn(self.base, reason)

    def test_configured_product_directory_requires_red(self):
        self.git("reset", "-q", "--hard", self.base)
        os.makedirs(os.path.join(self.wt, "tests"))
        change = self.commit("tests/tool.py", "test(source): premise — 調整工具（#395）\n\n原因：配合新介面")
        description = GOOD_BODY.format(red=change, green="")
        self.created(description)
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('[test]\nnot_tests = ["tests/"]\n')
        self.assertIn("紅", self.rejected(description))

    def created(self, description):
        gh = FakeGh()
        rc, result, _ = self.run_main(self.argv(body_file=self.write("check.md", description)), gh)
        self.assertEqual(rc, 0, result)
        self.assertEqual(len(gh.creates()), 1)

    def test_accepts_branch_sha_after_decision_word(self):
        for word in ("決定", "決策"):
            for length in (10, 16):
                with self.subTest(word=word, length=length):
                    self.created(self.description + f"\n依{word} {self.green[:length]} 修正\n")

    def test_accepts_numbers_and_words_that_are_not_shas(self):
        self.created(self.description + "\n日期 20261231，用語 defaced\n")

    def test_accepts_ten_digit_numbers_that_need_no_decision_prefix(self):
        for text in ("執行時間戳為 1234567890", f"參照 https://github.com/{REPO}/issues/395#issuecomment-1234567890",
                     "依決定 coordinator-1234567890"):
            with self.subTest(text=text):
                self.created(self.description + f"\n{text}\n")

    def test_accepts_alphabetic_text_that_needs_no_decision_prefix(self):
        for text in ("用語 abcdefabcd", "用語 abcdefabcdefabcd", "依決定 coordinator-abcdefabcd",
                     "依決定 lead-abcdefabcdefabcd"):
            with self.subTest(text=text):
                self.created(self.description + f"\n{text}\n")

    def test_accepts_document_change_when_red_requirement_is_unknown(self):
        self.git("reset", "-q", "--hard", self.base)
        document = self.commit("guide.md", "docs(guide): 補充說明（#395）")
        self.created(GOOD_BODY.format(red=document, green=""))


class CreateTest(Base):
    def assert_branch_label(self, kind, expected):
        gh = FakeGh(branch=f"{kind}/395-session-message-verify")
        self.run_main(self.argv(), gh)
        [(argv, _)] = gh.creates()
        labels = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--label"]
        self.assertEqual(labels, [expected])

    def test_feat_label_without_issue_labels(self):
        self.assert_branch_label("feat", "enhancement")

    def test_fix_label_without_issue_labels(self):
        self.assert_branch_label("fix", "bug")

    def test_docs_label_without_issue_labels(self):
        self.assert_branch_label("docs", "documentation")

    def test_issue_label_used_for_unmapped_branch_type(self):
        class LabelledIssueGh(FakeGh):
            def __call__(self, argv, env=None):
                if list(argv[:4]) == ["gh", "issue", "view", "395"]:
                    self.calls.append((list(argv), dict(env or {})))
                    return 0, json.dumps({"labels": [{"name": "bug"}]}), ""
                return super().__call__(argv, env)

        gh = LabelledIssueGh(branch="chore/395-session-message-verify")
        self.run_main(self.argv(), gh)
        [(argv, _)] = gh.creates()
        labels = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--label"]
        self.assertEqual(labels, ["bug"])

    def test_creates_pr_from_config_repo_base_and_head_branch_and_prints_url(self):
        gh = FakeGh()
        rc, res, lines = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["status"], "created")
        self.assertEqual(res["url"], PR_URL)
        self.assertIn(PR_URL, lines)
        [(argv, env)] = gh.creates()
        self.assertEqual(argv[argv.index("-R") + 1], REPO)
        self.assertEqual(argv[argv.index("--base") + 1], "agent")
        self.assertEqual(argv[argv.index("--head") + 1], BRANCH)
        self.assertEqual(argv[argv.index("--title") + 1], TITLE)
        self.assertEqual(argv[argv.index("--body-file") + 1], self.body)
        self.assertNotIn("--body", argv)
        self.assertEqual(env["GH_TOKEN"], TOKEN)

    def test_base_falls_back_to_origin_head_without_default_branch(self):
        cfg = self.write("config2.toml", f'[forge]\nhost = "github.com"\nrepo = "{REPO}"\n')
        gh = FakeGh(origin_head="origin/milestone/v2.0.0")
        rc, res, _ = self.run_main(self.argv(config=cfg), gh)
        self.assertEqual(rc, 0, res)
        [(argv, _)] = gh.creates()
        self.assertEqual(argv[argv.index("--base") + 1], "milestone/v2.0.0")

    def test_existing_pr_returns_url_after_another_red_green_pair(self):
        gh = FakeGh(existing=[OLD_URL])
        red = self.commit("test_status.py", RED_MESSAGE.format(behavior="驗證狀態"))
        self.commit("status.py", GREEN_MESSAGE.format(red=red))
        rc, result, _ = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "exists")
        self.assertEqual(result["url"], OLD_URL)
        self.assertEqual(gh.creates(), [])

    def test_fork_head_refused(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                owner = REPO.split("/")[0] if existing else "fork-owner"
                url = f"https://github.com/{owner}/software_factory_x.git"
                self.git("config", "remote.origin.url", url)
                self.git("update-ref", "refs/remotes/origin/" + BRANCH, self.green)
                gh = FakeGh()

                def run(argv, env=None):
                    if existing and list(argv[:3]) == ["gh", "pr", "list"]:
                        fields = argv[argv.index("--json") + 1].split(",")
                        pr = {"url": OLD_URL, "isCrossRepository": True, "headRefName": BRANCH,
                              "headRepositoryOwner": {"login": "fork-owner"},
                              "headRepository": {"name": "software_factory_x"}}
                        return 0, json.dumps([{k: pr[k] for k in fields if k in pr}]), ""
                    return gh(argv, env)

                rc, result, _ = self.run_main(self.argv(), run)
                self.assertEqual(rc, 2, result)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(gh.creates(), [])

    def test_unverified_push_source_refused(self):
        same = f"https://github.com/{REPO}"
        fork = "https://github.com/fork-owner/software_factory_x.git"
        for name, key, url, expected in (
            ("same", "remote.origin.pushurl", same, 0),
            ("fork_push", "remote.origin.pushurl", fork, 2),
            ("fork_ssh_push", "remote.origin.pushurl", "ssh://github.com/fork-owner/software_factory_x.git", 2),
            ("missing", None, None, 2),
        ):
            with self.subTest(source=name):
                if key:
                    self.git("config", key, url)
                else:
                    self.git("config", "--remove-section", "remote.origin")
                gh = FakeGh()
                rc, result, _ = self.run_main(self.argv(), gh)
                self.assertEqual(rc, expected, result)
                self.assertEqual(result["status"], "refused" if expected else "created")
                self.assertEqual(len(gh.creates()), 0 if expected else 1)

    def test_existing_open_pr_is_reported_without_creating_another(self):
        gh = FakeGh(existing=[OLD_URL])
        rc, res, lines = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["status"], "exists")
        self.assertEqual(res["url"], OLD_URL)
        self.assertIn(OLD_URL, lines)
        self.assertEqual(gh.creates(), [])
        [lst] = [c[0] for c in gh.calls if c[0][:3] == ["gh", "pr", "list"]]
        self.assertEqual(lst[lst.index("--head") + 1], BRANCH)
        self.assertEqual(lst[lst.index("-R") + 1], REPO)

    def test_gh_failure_is_exit_1_and_token_never_printed(self):
        gh = FakeGh(create_rc=1)
        rc, res, lines = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 1)
        self.assertEqual(res["status"], "failed")
        self.assertNotIn(TOKEN, "\n".join(lines))


class RefuseTest(Base):
    def refused(self, argv, gh=None, env=None):
        gh = gh or FakeGh()
        rc, res, _ = self.run_main(argv, gh, env)
        self.assertEqual(rc, 2, res)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(gh.creates(), [])
        return res

    def test_body_lint_failure_refused_with_its_errors(self):
        bad = self.write("bad.md", "## 事件\n沒有 Closes\n")
        res = self.refused(self.argv(body_file=bad))
        self.assertIn("Closes", res["reason"])

    def test_missing_token_refused(self):
        res = self.refused(self.argv(), env={"PATH": "/usr/bin"})
        self.assertIn("GH_TOKEN", res["reason"])

    def test_bad_title_file_refused(self):
        for name, text in (("empty.txt", ""), ("two.txt", "一\n二\n")):
            with self.subTest(name=name):
                self.refused(self.argv(title_file=self.write(name, text)))
        self.refused(self.argv(title_file=os.path.join(self.tmp, "missing.txt")))

    def test_protected_or_detached_head_refused(self):
        for branch in ("agent", "main", "", "random-branch", "unknown/395-session-message-verify"):
            with self.subTest(branch=branch):
                self.refused(self.argv(), FakeGh(branch=branch))

    def test_unmapped_branch_type_without_issue_labels_refused(self):
        self.refused(self.argv(), FakeGh(branch="chore/395-session-message-verify"))

    def test_no_base_anywhere_refused(self):
        cfg = self.write("config3.toml", f'[forge]\nhost = "github.com"\nrepo = "{REPO}"\n')
        self.refused(self.argv(config=cfg), FakeGh(origin_head=""))

    def test_config_without_repo_refused(self):
        cfg = self.write("config4.toml", '[workspace]\ndefault_branch = "agent"\n')
        self.refused(self.argv(config=cfg))

    def test_extra_or_abbreviated_arguments_refused(self):
        for extra in (["--repo", "other/repo"], ["--base", "main"], ["--head", "x"], ["--title", "t"],
                      ["--draft"], ["--body", "x"]):
            with self.subTest(extra=extra):
                self.refused(self.argv() + extra)
        self.refused(["--config", self.cfg, "--worktree", self.wt, "--title-f", self.title, "--body-file", self.body])
        self.refused(["--config", self.cfg, "--worktree", self.wt, "--body-file", self.body])


if __name__ == "__main__":
    unittest.main()
