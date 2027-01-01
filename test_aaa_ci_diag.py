"""TEMPORARY CI diagnostic: surface unittest failures as GitHub annotations.

The public Actions API exposes annotations but not job logs, so a failing
Windows unit-test step is otherwise a bare exit code. This module is
discovered first (name sorts early), patches TextTestResult, and re-emits
each failure/error as an ::error annotation. Delete once Windows CI is
green; it is not part of the product and must not ship in a release.
"""
import atexit
import platform
import sys
import traceback
import unittest

_MAX_EMITTED = 8
_state = {"seen": 0, "emitted": 0}


def _escape(text):
    return (text.replace("%", "%25").replace("\r", "%0D")
            .replace("\n", "%0A"))


def _emit(kind, test, err):
    _state["seen"] += 1
    if _state["emitted"] >= _MAX_EMITTED:
        return
    _state["emitted"] += 1
    text = "".join(traceback.format_exception(*err))[-2500:]
    msg = _escape(f"{kind} {test.id()}\n{text}")
    print(f"::error::{msg}", flush=True)


def _summary():
    if _state["seen"]:
        print("::notice::CI-diag summary: "
              f"{_state['seen']} failure(s)/error(s), "
              f"{_state['emitted']} annotated", flush=True)


if not getattr(unittest.TextTestResult, "_ci_diag", False):
    _orig_failure = unittest.TextTestResult.addFailure
    _orig_error = unittest.TextTestResult.addError

    def addFailure(self, test, err):
        _emit("FAIL", test, err)
        return _orig_failure(self, test, err)

    def addError(self, test, err):
        _emit("ERROR", test, err)
        return _orig_error(self, test, err)

    unittest.TextTestResult.addFailure = addFailure
    unittest.TextTestResult.addError = addError
    unittest.TextTestResult._ci_diag = True
    atexit.register(_summary)
    print("::notice::CI-diag installed on "
          f"{platform.system()} python {sys.version.split()[0]}",
          flush=True)


class CiDiagTests(unittest.TestCase):
    def test_diag_installed(self):
        self.assertTrue(unittest.TextTestResult._ci_diag)
