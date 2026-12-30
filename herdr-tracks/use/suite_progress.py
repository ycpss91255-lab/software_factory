import os
import sys

if __name__ == "__main__" and not sys.flags.safe_path:
    sys.path[0] = os.getcwd()

import json
import time
import unittest


class TimedResult(unittest.TextTestResult):
    def startTest(self, test):
        report(test.id())
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        report(None)


def report(name):
    event = json.dumps([os.getpid(), time.monotonic(), name])
    events.write((event + "\n").encode())


class TimedRunner(unittest.TextTestRunner):
    resultclass = TimedResult


if __name__ == "__main__":
    with open(os.environ.pop("FULL_SUITE_EVENTS"), "ab", buffering=0) as events:
        unittest.main(module=None, argv=["python -m unittest", *sys.argv[1:]], testRunner=TimedRunner)
