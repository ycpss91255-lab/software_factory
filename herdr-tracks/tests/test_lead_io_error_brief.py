import json
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_lead_io import SECRET, FakeRun, mk  # noqa: E402
from test_merge_binding import BIND, io_for, view  # noqa: E402
from test_merge_conflict_queue import QUEUE_MSG, status, with_graphql  # noqa: E402

BIG = json.dumps({"commits": [{"sha": f"{i:040x}", "message": "x" * 200} for i in range(400)]})
STDERR = "gh: HTTP 502: Bad Gateway (https://api.github.com/repos/org/repo/issues/7/labels)"


def issue_edit(out):
    r = FakeRun()
    r.on("gh", "issue", "edit", rc=1, out=out)
    io, _ = mk(r)
    with unittest.TestCase().assertRaises(lead_io.GhError) as cm:
        io.add_label(7, "area-x")
    return str(cm.exception)


def label_create(out):
    r = FakeRun()
    r.on("gh", "issue", "edit", rc=1, out="label 'area-x' not found")
    r.on("gh", "label", "create", rc=1, out=out)
    io, _ = mk(r)
    with unittest.TestCase().assertRaises(lead_io.GhError) as cm:
        io.add_label(7, "area-x")
    return str(cm.exception)


def enqueue(out):
    io, _, _ = with_graphql(io_for([view(), view(), view()], merge_out=QUEUE_MSG), [status(), status()],
                            enqueue=(1, out))
    with unittest.TestCase().assertRaises(lead_io.MergeError) as cm:
        io.merge(7, BIND)
    return str(cm.exception)


def merge_rejected(out):
    io, _, _ = with_graphql(io_for([view(), view(), view()], merge_rc=1, merge_out=out), [status(), status()])
    with unittest.TestCase().assertRaises(lead_io.MergeError) as cm:
        io.merge(7, BIND)
    return str(cm.exception)


SITES = {"issue_edit": issue_edit, "label_create": label_create, "enqueue": enqueue, "merge_rejected": merge_rejected}


class LeadIOErrorBriefTest(unittest.TestCase):
    def test_large_stdout_keeps_stderr_at_every_site(self):
        for name, site in SITES.items():
            with self.subTest(site=name):
                self.assertIn(STDERR, site(BIG + "\n" + STDERR))

    def test_messages_stay_bounded(self):
        for name, site in SITES.items():
            with self.subTest(site=name):
                self.assertLess(len(site(BIG + "\n" + STDERR)), 1000)

    def test_token_redacted_in_head_and_tail(self):
        for name, site in SITES.items():
            with self.subTest(site=name):
                msg = site(f"token {SECRET} " + BIG + f"\n{STDERR} token={SECRET}")
                self.assertNotIn(SECRET, msg)
                self.assertIn("<REDACTED>", msg)
                self.assertIn(STDERR, msg)

    def test_token_straddling_the_cut_points_is_redacted(self):
        for head, tail in zip(range(88, 104), range(288, 304)):
            out = "z" * head + SECRET + BIG + "\n" + STDERR + SECRET + "w" * tail
            for name, site in SITES.items():
                with self.subTest(site=name, head=head, tail=tail):
                    msg = site(out)
                    for i in range(len(SECRET) - 3):
                        for j in range(i + 4, len(SECRET) + 1):
                            self.assertNotIn(SECRET[i:j], msg)

    def test_short_output_kept_whole(self):
        for name, site in SITES.items():
            with self.subTest(site=name):
                self.assertIn(STDERR, site(STDERR))


if __name__ == "__main__":
    unittest.main()
