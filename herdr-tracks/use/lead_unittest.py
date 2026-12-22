import contextlib
import json
from pathlib import Path
import sys
import unittest


class Outcomes(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def identifiers(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from identifiers(test)
        else:
            yield test.id()


def main(path):
    result = Outcomes()
    with contextlib.redirect_stdout(sys.stderr):
        suite = unittest.TestLoader().discover(str(path.parent), pattern=path.name)
        found = sorted(identifiers(suite))
        suite.run(result)
    if (not found or not result.wasSuccessful() or result.skipped or result.expectedFailures
            or result.testsRun != len(found) or sorted(result.passed) != found):
        return 1
    print(json.dumps(found))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
