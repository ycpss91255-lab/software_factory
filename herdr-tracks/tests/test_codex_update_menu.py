import os
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import test_lead_run  # noqa: E402

NO_UPDATE = "check_for_update_on_startup=false"
ROLES = (("coding", "i7-codex-builder"), ("test_writer", "i7-codex-test-writer"),
         ("review", "i7-codex-review-spec-r1"), ("final_review", "i7-codex-review-final-r1"),
         ("tester", "i7-codex-tester-r1"))
REMOTE = ["--machine", "Win", "--ssh-target", "u@h.invalid", "--remote-home", "C:/r",
          "--cwd", "C:/r/work", "--remote-box", "work/.box"]


class Started(Exception):
    pass


def configs(argv):
    return [argv[i + 1] for i, x in enumerate(argv) if x == "-c"]


def started_args(role, name, kind="codex", extra=()):
    tmp = _paths.tmpdir()
    r, drive, _ = test_lead_run.make(tmp)
    r.settings = {}
    os.makedirs(r.wt_path, exist_ok=True)
    drive.on("i7", test_lead_run.ok({}))
    r._step(name, kind, "acct", role, "t", {"type": "object"})
    calls = []

    def herdr(*a, **k):
        if a[:2] == ("agent", "start"):
            calls.append(a)
            raise Started
        return {}
    with mock.patch.object(sys, "argv", [*drive.calls[-1][2:], *extra]), mock.patch.object(hd, "MACHINE", None), \
            mock.patch.dict(hd.SSH), mock.patch.object(hd, "agent_status", return_value=None), \
            mock.patch.object(hd, "herdr", side_effect=herdr), mock.patch.object(hd, "scp_get", return_value=False), \
            mock.patch.object(hd, "wait_shell_ready"), \
            mock.patch.object(hd.team_layout, "ensure_slot", return_value={"pane_id": "p1", "created": True}):
        try:
            hd.run()
        except Started:
            pass
    return list(calls[0][calls[0].index("--") + 1:])


class CodexUpdateMenuTest(unittest.TestCase):
    def test_every_local_role_starts_codex_without_the_update_check(self):
        for role, name in ROLES:
            with self.subTest(role=role):
                self.assertEqual(configs(started_args(role, name)), [hd.CODEX_MARKERS, NO_UPDATE,
                                  "notice.hide_rate_limit_model_nudge=true"])

    def test_every_remote_role_starts_codex_without_the_update_check(self):
        probe = mock.Mock(returncode=128, stdout="", stderr="fatal: not a git repository")
        for role, name in ROLES:
            with self.subTest(role=role), mock.patch("subprocess.run", return_value=probe):
                self.assertEqual(configs(started_args(role, name, extra=REMOTE)), [NO_UPDATE,
                                  "notice.hide_rate_limit_model_nudge=true"])

    def test_other_clis_do_not_get_the_codex_setting(self):
        for kind in ("claude", "agy"):
            with self.subTest(kind=kind):
                self.assertNotIn(NO_UPDATE, hd.start_args(kind, "n"))


if __name__ == "__main__":
    unittest.main()
