from collections import Counter
import functools
import json
import os
from pathlib import Path
import sys
import traceback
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


class Reasons(unittest.TestResult):
    def __init__(self, path):
        super().__init__()
        self.path = os.path.realpath(path)
        self.reasons = {}
        self.module = []
        self.places = {}

    def locate(self, test, err):
        self.places.setdefault(test.id(), []).append(
            [line for frame, line in traceback.walk_tb(err[2])
             if os.path.realpath(frame.f_code.co_filename) == self.path])

    def note(self, test, *reasons):
        if isinstance(test, unittest.TestCase) and type(test).__name__ != "_FailedTest":
            self.reasons.setdefault(test.id(), []).extend(reasons)
        else:
            self.module.extend(reason.rstrip().splitlines()[-1] for reason in reasons)

    def addSuccess(self, test):
        self.note(test)

    def addFailure(self, test, err):
        self.locate(test, err)
        self.note(test, f"{err[0].__name__}: {err[1]}")

    addError = addFailure

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.locate(test, err)
            self.note(test, f"{subtest.id()} {err[0].__name__}: {err[1]}")

    def addSkip(self, test, reason):
        self.note(test, f"skip: {reason}")

    def addExpectedFailure(self, test, err):
        self.note(test, "expectedFailure")

    def addUnexpectedSuccess(self, test):
        self.note(test, "unexpectedSuccess")


def count_assertions():
    counts, active = Counter(), []

    def counted(method):
        @functools.wraps(method)
        def call(test, *args, **kwargs):
            if active:
                return method(test, *args, **kwargs)
            counts[test.id()] += 1
            active.append(method)
            try:
                return method(test, *args, **kwargs)
            finally:
                active.clear()
        return call

    for name in dir(unittest.TestCase):
        if name.startswith("assert") or name == "fail":
            setattr(unittest.TestCase, name, counted(getattr(unittest.TestCase, name)))
    return counts


def report_reasons(path):
    result = Reasons(path)
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as report:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        counts = count_assertions()
        unittest.TestLoader().discover(str(path.parent), pattern=path.name).run(result)
        json.dump(dict(tests=result.reasons, module=result.module, asserts=counts,
                       places=result.places, source=path.read_text(encoding="utf-8")), report)
    return 0


def main(path):
    result = Outcomes()
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as report:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        suite = unittest.TestLoader().discover(str(path.parent), pattern=path.name)
        found = sorted(identifiers(suite))
        suite.run(result)
        if (not found or not result.wasSuccessful() or result.skipped or result.expectedFailures
                or result.testsRun != len(found) or sorted(result.passed) != found):
            return 1
        json.dump(found, report)
    return 0


if __name__ == "__main__":
    sys.exit((report_reasons if sys.argv[2:] == ["--reasons"] else main)(Path(sys.argv[1])))
