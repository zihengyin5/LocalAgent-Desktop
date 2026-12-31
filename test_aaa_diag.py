"""Emit failures as GitHub annotations so CI logs are diagnosable via API."""
import unittest

_orig_failure = unittest.TextTestResult.addFailure
_orig_error = unittest.TextTestResult.addError


def _emit(kind, test, err):
    import traceback
    text = "".join(traceback.format_exception(*err))[-2500:]
    esc = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error::{kind} {test} {esc}", flush=True)


def addFailure(self, test, err):
    _emit("FAIL", test, err)
    return _orig_failure(self, test, err)


def addError(self, test, err):
    _emit("ERROR", test, err)
    return _orig_error(self, test, err)


unittest.TextTestResult.addFailure = addFailure
unittest.TextTestResult.addError = addError


class DiagTests(unittest.TestCase):
    def test_diag_installed(self):
        self.assertIs(unittest.TextTestResult.addFailure, addFailure)
        self.assertIs(unittest.TextTestResult.addError, addError)
