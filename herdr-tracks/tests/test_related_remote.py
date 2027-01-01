import json
import unittest

import _paths
import test_shared_review_data as shared


class RelatedRemoteTest(unittest.TestCase):
    def setUp(self):
        self.review = shared.SharedReviewTest()
        self.review.setUp()
        self.names = [f"tests/test_case_{i}.py" for i in range(4)]
        self.runner = self.review.s.r

    def test_interrupted_local_review_reuses_only_same_head(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.setUp()
                review = self.review
                calls = review.related_files(self.names)
                config = self.runner.config
                shell = self.runner.sh

                def interrupt(argv, **kwargs):
                    if argv[-1] == self.names[2] and len(calls) == 2:
                        calls.append(argv)
                        raise KeyboardInterrupt
                    return shell(argv, **kwargs)

                self.runner.sh = interrupt
                with self.assertRaises(KeyboardInterrupt):
                    self.runner.verify(7)
                self.assertEqual([a[-1] for a in calls], self.names[:3])
                review.restart()
                review.s.r.config = config
                if changed:
                    review.head = "d" * 40
                    snap = review.s.io.snap
                    snap.update(head_sha=review.head, body=snap["body"].replace(shared.G, review.head),
                                commits=[shared.red(), shared.green("bld", sha=review.head)])
                result = review.verify_with_restarts()
                self.assertEqual(result.get("review"), "pass", result)
                expected = self.names if changed else self.names[2:]
                self.assertEqual([a[-1] for a in calls[3:]], expected)
                packet = json.loads(review.packet().read_text())
                self.assertEqual(packet["head"], review.head)
                self.assertEqual([c["command"][-1] for c in packet["checks"] if c["kind"] == "related"],
                                 self.names)
