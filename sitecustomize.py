"""TEMPORARY CI diagnostic: surface unittest failures as annotations.

Removed once Windows CI is green; not part of the product.
"""
import traceback
import unittest


def _annotate(kind, test, err):
    text = "".join(traceback.format_exception(*err))[-1500:]
    msg = f"{kind}: {test.id()}\n{text}"
    msg = msg.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error title=CI-diag::{msg}", flush=True)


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
