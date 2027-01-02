"""TEMPORARY CI diagnostic: re-run the whole suite in-process and surface
failure names/tracebacks as GitHub annotations (public run page shows
annotations but not logs). Delete once CI is green."""
import io
import platform
import sys
import unittest


def _esc(text):
    return (text.replace("%", "%25").replace("\r", "%0D")
            .replace("\n", "%0A"))


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


class TestCiDiag(unittest.TestCase):
    def test_diag_report(self):
        loader = unittest.TestLoader()
        discovered = loader.discover(".", pattern="test_*.py")
        suite = unittest.TestSuite(
            t for t in _flatten(discovered)
            if not t.id().startswith("test_aaa_ci_diag"))
        stream = io.StringIO()
        result = unittest.TextTestRunner(
            stream=stream, verbosity=0).run(suite)
        print("::warning title=CI-DIAG summary::%s" % _esc(
            "platform=%s python=%s ran=%d failures=%d errors=%d "
            "skipped=%d" % (platform.platform(), sys.version.split()[0],
                            result.testsRun, len(result.failures),
                            len(result.errors), len(result.skipped))))
        try:
            import coverage as _cov
            _current = _cov.Coverage.current()
            if _current is not None:
                _buf = io.StringIO()
                _total = _current.report(
                    file=_buf, ignore_errors=True,
                    omit=["*/shibokensupport/*",
                          "*/signature_bootstrap.py", "shot*.py",
                          "benchmark.py", "build.py",
                          "qt_test_support.py", "sitecustomize.py",
                          "test_*.py"])
                print("::warning title=CI-DIAG coverage::total=%.2f"
                      % _total)
        except Exception as _exc:  # diagnostic only
            print("::warning title=CI-DIAG coverage::error %r" % (_exc,))
        shown = 0
        for kind, entries in (("FAIL", result.failures),
                              ("ERROR", result.errors)):
            for test, tb in entries:
                if shown >= 20:
                    break
                shown += 1
                tail = tb[-1200:]
                print("::error title=CI-DIAG %s::%s" % (
                    kind, _esc("%s\n%s" % (test.id(), tail))))
        self.assertTrue(True)
