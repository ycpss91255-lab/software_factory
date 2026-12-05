"""審查結果綁定 patch-id（#307）：PR diff（merge-base..head）的 patch-id 不變就沿用上一輪的審查結果，不重開 reviewer 與 tester；
變了才走每輪重啟（#247）。patch-id 用暫存 git repo 實算；Runner 用假 herdr 與假 herdr_drive（同 test_round_restart_runner）。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import round_restart as rr  # noqa: E402
from handoff import check_comment  # noqa: E402
from test_lead_run import PASS_CHECKS, finding, ok  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402

RETURN = "1. [major] x.py: 壞了 → 修"
# 未通過的必填檢查項一律擋（#306 的重現證據分流只降級 findings，不降級檢查項），用它做出「退回」的一輪
SPEC_FAIL = finding("spec", checks=[dict(PASS_CHECKS["spec"][0], **{"pass": False, "reason": "壞了"})] + PASS_CHECKS["spec"][1:])


class Repo:
    """暫存 git repo：agent 是基底分支（以 refs/remotes/origin/agent 代表遠端），f 是 PR 分支。"""

    def __init__(self):
        self.path = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "agent")
        self.write("base.txt", "base\n")
        self.commit("base")
        self.publish()
        self.git("checkout", "-q", "-b", "f")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.path, "-c", "user.name=t", "-c", "user.email=1+t@users.noreply.github.com",
                               "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, text, mode="w"):
        with open(os.path.join(self.path, name), mode) as f:
            f.write(text)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def publish(self):
        self.git("update-ref", "refs/remotes/origin/agent", "agent")

    def advance_base(self, name="other.txt"):
        """基底分支多一個與 PR 無關的 commit，PR 分支以 merge commit 併入（不 rebase）。"""
        self.git("checkout", "-q", "agent")
        self.write(name, "unrelated\n")
        self.commit(f"base moves: {name}")
        self.publish()
        self.git("checkout", "-q", "f")
        self.git("merge", "-q", "--no-edit", "origin/agent")

    def pid(self):
        return rr.patch_id(self.path, "origin/agent")

    def merge_base(self):
        return self.git("merge-base", "origin/agent", "HEAD")


def pr_repo():
    r = Repo()
    r.write("a.py", "if x:\n    y()\nz()\n")
    r.commit("feat: a")
    return r


class PatchIdTest(unittest.TestCase):
    def test_merging_the_base_moves_the_merge_base_but_keeps_the_patch_id(self):
        r = pr_repo()
        before, mb = r.pid(), r.merge_base()
        r.advance_base()
        self.assertNotEqual(r.merge_base(), mb)
        self.assertTrue(before)
        self.assertEqual(r.pid(), before)

    def test_a_whitespace_only_change_changes_the_patch_id(self):
        r = pr_repo()
        before = r.pid()
        r.write("a.py", "if x:\n    y()\n    z()\n")   # 只改縮排：Python 的行為就變了
        r.commit("indent")
        self.assertNotEqual(r.pid(), before)

    def test_a_trailing_space_change_changes_the_patch_id(self):
        r = pr_repo()
        before = r.pid()
        r.write("a.py", "if x:\n    y() \nz()\n")
        r.commit("space")
        self.assertNotEqual(r.pid(), before)

    def test_rewording_the_commit_message_keeps_the_patch_id(self):
        r = pr_repo()
        before = r.pid()
        r.git("commit", "-q", "--amend", "-m", "feat: a, reworded")
        self.assertEqual(r.pid(), before)

    def test_an_empty_commit_keeps_the_patch_id(self):
        r = pr_repo()
        before = r.pid()
        r.git("commit", "-q", "--allow-empty", "-m", "chore: nothing")
        self.assertEqual(r.pid(), before)

    def test_a_new_file_changes_the_patch_id(self):
        r = pr_repo()
        before = r.pid()
        r.write("b.py", "print(1)\n")
        r.commit("feat: b")
        self.assertNotEqual(r.pid(), before)

    def test_a_binary_content_change_changes_the_patch_id(self):
        r = pr_repo()
        r.write("blob.bin", b"\x00\x01\x02" * 10, "wb")
        r.commit("bin")
        before = r.pid()
        r.write("blob.bin", b"\x00\x01\x03" * 10, "wb")
        r.commit("bin2")
        self.assertNotEqual(r.pid(), before)

    def test_nothing_to_compute_is_none(self):
        r = Repo()
        self.assertIsNone(r.pid())                                   # diff 為空
        self.assertIsNone(rr.patch_id(r.path, "origin/nope"))       # 找不到基底
        self.assertIsNone(rr.patch_id(tempfile.mkdtemp(), "origin/agent"))   # 不是 git repo
        self.assertIsNone(rr.patch_id(os.path.join(r.path, "missing"), "origin/agent"))
        self.assertIsNone(rr.patch_id(r.path, None))

    def test_computing_does_not_touch_the_branch(self):
        r = pr_repo()
        r.advance_base()
        head, refs = r.git("rev-parse", "HEAD"), r.git("for-each-ref")
        r.pid()
        self.assertEqual(r.git("rev-parse", "HEAD"), head)
        self.assertEqual(r.git("for-each-ref"), refs)


def state(*rounds):
    return {"rounds": {str(k): v for k, v in rounds}}


def done(pid, review="pass", pr=12, feedback="", head="h" * 40):
    """有結果的一輪；記錄要有 head 才可沿用（#358），沒有 head 的舊記錄見 test_verdict_reuse。"""
    return {"pr": pr, "head": head, "patch_id": pid, "verdict": {"review": review, "feedback": feedback}}


class ReusableVerdictTest(unittest.TestCase):
    def test_same_patch_and_pr_reuses_the_latest_verdict(self):
        st = state((1, done("p1", "return", feedback=RETURN)))
        self.assertEqual(rr.reusable_verdict(st, 2, 12, "p1"), (1, {"review": "return", "feedback": RETURN}))

    def test_a_changed_patch_is_not_reused(self):
        self.assertIsNone(rr.reusable_verdict(state((1, done("p1"))), 2, 12, "p2"))

    def test_another_pr_is_not_reused(self):
        self.assertIsNone(rr.reusable_verdict(state((1, done("p1", pr=5))), 2, 12, "p1"))

    def test_an_unknown_patch_is_never_reused(self):
        self.assertIsNone(rr.reusable_verdict(state((1, done(None))), 2, 12, None))
        self.assertIsNone(rr.reusable_verdict(state((1, done("p1"))), 2, 12, None))

    def test_only_the_latest_round_with_a_verdict_counts(self):
        st = state((1, done("p1")), (2, done("p2", "return")))
        self.assertIsNone(rr.reusable_verdict(st, 3, 12, "p1"))   # 內容改回第 1 輪的樣子：仍要重審
        self.assertEqual(rr.reusable_verdict(st, 3, 12, "p2")[0], 2)

    def test_a_round_without_a_verdict_is_skipped_and_the_current_round_is_ignored(self):
        st = state((1, done("p1")), (2, {"restarted": True}), (3, done("p1")))
        self.assertEqual(rr.reusable_verdict(st, 3, 12, "p1")[0], 1)
        self.assertIsNone(rr.reusable_verdict(state(), 1, 12, "p1"))

    def test_record_verdict_merges_into_the_round_record(self):
        box = tempfile.mkdtemp()
        rr.update_state(box, 7, fix_rounds=1, rounds={"1": {"restarted": True, "agents": {"spec": {"id": "spec-r1"}}}})
        rr.record_verdict(box, 7, 1, 12, "p1", False, RETURN)
        st = rr.read_state(box, 7)
        self.assertEqual(st["fix_rounds"], 1)
        self.assertEqual(st["rounds"]["1"]["agents"]["spec"]["id"], "spec-r1")
        self.assertEqual(st["rounds"]["1"]["verdict"], {"review": "return", "feedback": RETURN, "suggestions": [], "pre_existing": []})
        self.assertEqual((st["rounds"]["1"]["pr"], st["rounds"]["1"]["patch_id"]), (12, "p1"))


def bind(s, head):
    """假 PR 綁定（#313）：head 取 s.head，測試改 s.head 代表 PR 有了新的 commit。"""
    s.head = head
    s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": s.head, "head_ref": "feat/7-demo"}


def ids(*values):
    seq = list(values)
    return lambda: seq.pop(0) if len(seq) > 1 else seq[0]


class RunnerReuseTest(unittest.TestCase):
    def returned_then(self, *pids, **kw):
        """第 1 輪（head a…）退回；修正後 head 換成 b…（例如只 merge 了基底），patch-id 依 pids。"""
        s = Setup(patch_id_fn=ids(*pids), **kw)
        bind(s, "a" * 40)
        s.drive.on("review-spec", ok(SPEC_FAIL),
                   ok(finding("spec")))
        first = s.r.verify(7)
        self.assertEqual(first["review"], "return")
        s.r.fix(7, first["feedback"])
        s.head = "b" * 40
        return s, first

    def test_an_unchanged_patch_reuses_the_verdict_and_restarts_nobody(self):
        s, first = self.returned_then("p1")
        closes, calls = len(s.closes()), len(s.drive.calls)
        res = s.r.verify(7)
        self.assertEqual({**res, "binding": None}, {**first, "binding": None})   # 驗收對象綁本輪的 head，其餘相同
        self.assertEqual(len(s.closes()), closes)
        self.assertEqual([c for c in s.drive.calls[calls:] if "review" in " ".join(c) or "tester" in " ".join(c)], [])
        self.assertNotIn("i7-claude-review-spec-r2", s.live())
        self.assertIn("i7-claude-review-spec", s.live())

    def test_the_reuse_is_noted_in_a_handoff_comment(self):
        s, _ = self.returned_then("p1")
        s.r.verify(7)
        body = s.io.posted[-1]
        self.assertIn("沿用第 1 輪", body)
        self.assertIn("patch-id", body)
        self.assertIn("<!-- herdr-tracks:review-reuse:2 pr=12 from=1 patch=p1 -->", body)
        self.assertEqual(check_comment(body), [])
        self.assertEqual([m[0] for m in rr.parse_markers(s.io.posted)], [1])   # 沿用不算重啟輪次標記

    def test_the_reused_round_is_recorded_in_the_state_file(self):
        s, first = self.returned_then("p1")
        s.r.verify(7)
        rec = rr.read_state(s.box, 7)["rounds"]["2"]
        self.assertEqual(rec["reused_from"], 1)
        self.assertEqual(rec["patch_id"], "p1")
        self.assertEqual(rec["verdict"], {"review": "return", "feedback": first["feedback"],
                                          "suggestions": first["suggestions"], "pre_existing": first["pre_existing"]})
        self.assertNotIn("agents", rec)

    def test_pre_existing_issues_of_the_reused_round_still_reach_the_final_handoff(self):
        s, _ = self.returned_then("p1")
        st = rr.read_state(s.box, 7)
        st["rounds"]["1"]["verdict"]["pre_existing"] = ["[spec] a.py: 舊問題（base abc1234 重現：cmd）"]
        rr.update_state(s.box, 7, rounds=st["rounds"])
        s.r.ctx.pop("pre_existing", None)   # 新的 lead_run 行程：記憶體裡沒有先前累積的既有問題
        self.assertEqual(s.r.verify(7)["pre_existing"], ["[spec] a.py: 舊問題（base abc1234 重現：cmd）"])

    def test_a_reused_verdict_is_bound_to_the_head_read_in_this_round(self):
        s, _ = self.returned_then("p1")
        # 只 merge 了基底：head SHA 變了、patch-id 沒變；沿用的結果要綁本輪讀到的 head（#313 合併時逐項比對）
        s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": "b" * 40, "head_ref": "feat/7-demo"}
        res = s.r.verify(7)
        self.assertEqual(rr.read_state(s.box, 7)["rounds"]["2"]["reused_from"], 1)
        self.assertEqual(res["binding"]["head_sha"], "b" * 40)

    def test_a_changed_patch_restarts_as_usual(self):
        s, _ = self.returned_then("p1", "p2")
        res = s.r.verify(7)
        self.assertEqual(res["review"], "pass")
        self.assertIn("i7-claude-review-spec-r2", s.live())
        self.assertNotIn("i7-claude-review-spec", s.live())
        self.assertEqual([m[0] for m in rr.parse_markers(s.io.posted)], [1, 2])
        self.assertNotIn("review-reuse", "".join(s.io.posted))
        self.assertEqual(rr.read_state(s.box, 7)["rounds"]["2"]["verdict"]["review"], "pass")

    def test_an_unknown_patch_restarts_as_usual(self):
        s, _ = self.returned_then(None)
        s.r.verify(7)
        self.assertIn("i7-claude-review-spec-r2", s.live())

    def test_a_rerun_of_the_reused_round_does_not_post_again(self):
        s, first = self.returned_then("p1")
        s.r.verify(7)
        posted = len(s.io.posted)
        s.r.ctx["round"] -= 1   # 重跑：續跑判定把輪次設回 fix_rounds，verify 再加 1 = 同一輪
        self.assertEqual(s.r.verify(7)["feedback"], first["feedback"])
        self.assertEqual(len(s.io.posted), posted)

    def test_the_round_after_a_reuse_retires_the_agents_of_the_round_that_ran(self):
        s, _ = self.returned_then("p1", "p1", "p2")
        s.r.verify(7)          # 第 2 輪沿用
        s.r.fix(7, RETURN)
        s.head = "c" * 40
        s.r.verify(7)          # 第 3 輪內容變了：重啟，關掉的是第 1 輪的 agent
        self.assertIn("i7-claude-review-spec-r3", s.live())
        retired = rr.read_state(s.box, 7)["rounds"]["3"]["retired"]
        self.assertTrue(retired)
        self.assertEqual({r["round"] for r in retired}, {1})
        self.assertEqual(rr.sequence_problems(rr.read_state(s.box, 7)), [])


class RunnerGitTest(unittest.TestCase):
    """預設的 patch-id 在 worktree 以 origin/<base> 計算：只 merge 基底沿用，內容改了重審。"""

    def test_merge_only_reuses_and_a_new_file_restarts(self):
        repo = pr_repo()
        s = Setup()
        s.r.wt_path = repo.path
        s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": repo.git("rev-parse", "HEAD"),
                                      "head_ref": "feat/7-demo"}
        s.drive.on("review-spec", ok(SPEC_FAIL),
                   ok(finding("spec")))
        self.assertEqual(s.r.verify(7)["review"], "return")
        s.r.fix(7, RETURN)
        repo.advance_base()
        self.assertEqual(s.r.verify(7)["review"], "return")      # 只 merge 了基底：沿用
        self.assertNotIn("i7-claude-review-spec-r2", s.live())
        s.r.fix(7, RETURN)
        repo.write("b.py", "print(1)\n")
        repo.commit("fix: b")
        self.assertEqual(s.r.verify(7)["review"], "pass")        # 內容變了：重審
        self.assertIn("i7-claude-review-spec-r3", s.live())


class DocsTest(unittest.TestCase):
    def test_lead_doc_describes_the_patch_id_reuse(self):
        path = os.path.join(HERE, "..", "skills", "tdd-workflow", "references", "lead.md")
        with open(path, encoding="utf-8") as f:
            doc = f.read()
        for needle in ("審查結果綁定 patch-id（#307）", "git patch-id --verbatim", "merge-base", "不 rebase", "reuse_round",
                       "review-reuse", "沿用", "每輪重啟（#247）", "縮排", "commit 訊息", "新增檔案", "patch_id", "verdict",
                       "reused_from", "算不出來", "內容改過又改回", "lead 程式判定"):
            self.assertIn(needle, doc, needle)


if __name__ == "__main__":
    unittest.main()
