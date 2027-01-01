import io
import json
from contextlib import redirect_stdout

from test_expand import Env, FakeGh, issue, setUpModule
import coordinator
import forge_state


def waiting():
    data = issue(790, body="## 驗收標準\n- [ ] 部署後由 coordinator 實測\n\nBlocked by #801",
                 blocked_by=[(801, "OPEN")])
    data.update(labels=[{"name": "等待啟用"}], comments=[
        {"author": {"login": "lead-acct"}, "body": "PR #800 已合併，等待啟用，受 #801 阻擋。"}])
    return data


class ActivationQueue(Env):
    def test_expand_prioritizes_activation_blocker(self):
        self.CAP = 0
        self.gh = FakeGh({10: issue(10), 790: waiting(), 801: issue(801)})
        rc, out, err = self.batch("10,790,801")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [])
        self.CAP = 1
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.summary(out)["ready"], [801])

    def test_status_lists_waiting_feature_and_blocker(self):
        self.gh = FakeGh({790: issue(790)})
        rc, out, err = self.batch("790")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [790])

        def read(*args):
            if args[:2] == ("pr", "view"):
                return json.dumps({"state": "MERGED"})
            return json.dumps([waiting()] if args[1] == "list" else waiting())

        stream = io.StringIO()
        with redirect_stdout(stream):
            rc = coordinator.main(["status", "--state", self.state, "--refresh"], run=self.herdr,
                                  forge=forge_state.GitHubForge("o/r", read, {"lead-acct"}), now=101)
        self.assertEqual(rc, 0)
        self.assertIn("#790", stream.getvalue())
        self.assertIn("等待啟用", stream.getvalue())
        self.assertIn("#801", stream.getvalue())
