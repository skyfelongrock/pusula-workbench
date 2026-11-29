"""Trusted unittest subprocess entry point. Executed by file path with python -I -B."""

import json
from pathlib import Path
import sys
import unittest


class RecordingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.cases = []

    def record(self, test, status, detail=""):
        self.cases.append({"id": test.id(), "status": status, "detail": detail})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "passed")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "failed", self.failures[-1][1])

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "error", self.errors[-1][1])

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "skipped", str(reason))

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, "expected_failure", self.expectedFailures[-1][1])

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "unexpected_success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.record(subtest, "failed", self._exc_info_to_string(err, test))


def main():
    start_dir, pattern, output = sys.argv[1:]
    sys.path.insert(0, str(Path.cwd()))
    suite = unittest.defaultTestLoader.discover(start_dir=start_dir, pattern=pattern)
    result = RecordingResult()
    suite.run(result)
    with open(output, "x", encoding="utf-8") as handle:
        json.dump({"tests_run": result.testsRun, "cases": result.cases}, handle, ensure_ascii=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
