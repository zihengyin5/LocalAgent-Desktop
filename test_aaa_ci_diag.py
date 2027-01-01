"""TEMP diagnostic: annotate unittest failures for Windows CI (revert next)."""
import unittest

_orig_failure = unittest.TextTestResult.addFailure
_orig_error = unittest.TextTestResult.addError

def _annotate(kind, test, err):
    msg = str(err[1])[:500].replace("\n", " ")
    print(f"::error title=CI-DIAG {kind}::{test.id()} :: {msg}", flush=True)

def addFailure(self, test, err):
    _annotate("FAIL", test, err)
    return _orig_failure(self, test, err)

def addError(self, test, err):
    _annotate("ERROR", test, err)
    return _orig_error(self, test, err)

unittest.TextTestResult.addFailure = addFailure
unittest.TextTestResult.addError = addError
