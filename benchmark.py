"""Small, synthetic offscreen benchmarks. Run from a desktop development environment.

Usage:
    python benchmark.py [--repeats N] [--json]

These numbers cover local UI/retrieval work only, with synthetic data and a
mocked model stream. They exclude real model inference, network latency and
Windows composition, and are comparable only between runs on the same
machine, interpreter, Qt backend, scaling and power settings. Paste the
--json output (which records that environment) when claiming a performance
change; never turn these medians into timing assertions in unit tests.
"""
import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

RESULTS = []


def bench(name, action, repeats=9):
    action()  # one warm-up, not timed
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        action()
        samples.append((time.perf_counter() - start) * 1000)
    ordered = sorted(samples)
    result = {
        "name": name,
        "samples": repeats,
        "min_ms": round(ordered[0], 3),
        "median_ms": round(statistics.median(samples), 3),
        # Nearest-rank p95; with few samples this is close to the max, which
        # is the honest reading at these repeat counts.
        "p95_ms": round(ordered[max(0, -(-95 * repeats // 100) - 1)], 3),
        "max_ms": round(ordered[-1], 3),
    }
    RESULTS.append(result)
    print(f"{name} median {result['median_ms']:.3f} ms "
          f"(min {result['min_ms']:.3f}, p95 {result['p95_ms']:.3f}, "
          f"max {result['max_ms']:.3f}, {repeats} samples)")
    return result


def environment():
    info = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "qt_platform": os.environ.get("QT_QPA_PLATFORM", ""),
        "window": "1120x760",
        "synthetic": True,
    }
    try:
        from PySide6 import __version__ as pyside_version
        info["pyside6"] = pyside_version
    except Exception:
        info["pyside6"] = "unavailable"
    try:
        from version import __version__ as app_version
        info["app_version"] = app_version
    except Exception:
        info["app_version"] = "unavailable"
    return info


def run(directory, repeats=9):
    import main
    app = main.QApplication([])
    with patch.object(main, "STORE", directory / "chat.json"), patch.object(main.Services, "start"):
        window = main.Window()
        window.resize(1120, 760)
        window.lang.setCurrentText("English")
        window.show()
        app.processEvents()
        window.messages.extend(
            dict(role="user" if i % 2 else "assistant",
                 content=f"**Turn {i}**  " + "Local text " * 14 + "\n\n- item")
            for i in range(400))
        window.render()

        def update():
            window.messages.append(dict(role="assistant", content="**Completed** response."))
            window.render(preserve_scroll=True)
            app.processEvents()

        bench("Append after 400 messages", update, repeats)
        worker = main.Worker("chat", {})
        window.worker = worker
        worker.chunk.connect(window.chunk)
        events = [{"message": {"content": "abc "}}] * 500

        def stream():
            window.answer_chunks = []
            with patch.object(main.core, "stream", return_value=iter(events)):
                worker.run()
            window.flush_stream()
            app.processEvents()
            window.render()

        bench("500-token burst and redraw", stream, max(3, repeats // 2))
        window.worker = None
        store = window.memory
        store.file.data = [dict(id=str(i), text=f"I like bus number {i} 和 日本語 テスト" * 5,
                                tags=["auto"], updated="1") for i in range(500)]
        bench("Warm lexical recall over 500 memories",
              lambda: store.retrieve("bus 123"), repeats)
        vectors = store.vectors
        vectors.embed = lambda batch: [[0.3, 0.5, 0.2] * 256 for _ in batch]
        texts = {str(i): str(i) for i in range(500)}
        bench("Warm synthetic 500 x 768 vectors",
              lambda: vectors.rank("memory", "query", texts, [1] * 500), repeats)
        bench("Construct and load populated cache",
              lambda: main.embeddings.VectorIndex(directory).file,
              max(3, repeats // 2))
        window.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeats", type=int, default=9,
                        help="timed samples per benchmark (default 9, min 3)")
    parser.add_argument("--json", action="store_true",
                        help="also print a JSON summary with environment metadata")
    args = parser.parse_args(argv)
    if args.repeats < 3:
        parser.error("--repeats must be at least 3")
    with tempfile.TemporaryDirectory() as home, patch.dict(
        os.environ, HOME=home, USERPROFILE=home, LOCALAGENT_NO_BOOTSTRAP="1",
        QT_QPA_PLATFORM="offscreen"
    ):
        run(Path(home), args.repeats)
    if args.json:
        print(json.dumps({"environment": environment(), "results": RESULTS},
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
