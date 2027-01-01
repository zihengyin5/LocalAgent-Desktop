"""TEMPORARY CI diagnostic, removed once Windows CI is green."""
import traceback
import unittest


def _annotate(kind, test, err):
    text = "".join(traceback.format_exception(*err))[-1500:]
    msg = f"{kind}: {test.id()}\n{text}"
    msg = msg.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error title=CI-diag::{msg}", flush=True)


if not getattr(unittest.TestResult, "_ci_diag", False):
    _orig_failure = unittest.TestResult.addFailure
    _orig_error = unittest.TestResult.addError

    def addFailure(self, test, err):
        _annotate("FAIL", test, err)
        return _orig_failure(self, test, err)

    def addError(self, test, err):
        _annotate("ERROR", test, err)
        return _orig_error(self, test, err)

    unittest.TestResult.addFailure = addFailure
    unittest.TestResult.addError = addError
    unittest.TestResult._ci_diag = True


class CiDiagTests(unittest.TestCase):
    def test_diag_installed(self):
        self.assertTrue(unittest.TestResult._ci_diag)
