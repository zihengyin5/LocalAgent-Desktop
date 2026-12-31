"""Small, synthetic offscreen benchmarks. Run from a desktop development environment."""
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def bench(name, action, repeats=9):
    action()
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        action()
        samples.append((time.perf_counter() - start) * 1000)
    print(f"{name} median {statistics.median(samples):.3f} ms ({repeats} samples)")


def run(directory):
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

        bench("Append after 400 messages", update)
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

        bench("500-token burst and redraw", stream, 5)
        window.worker = None
        store = window.memory
        store.file.data = [dict(id=str(i), text=f"I like bus number {i} 和 日本語 テスト" * 5,
                                tags=["auto"], updated="1") for i in range(500)]
        bench("Warm lexical recall over 500 memories", lambda: store.retrieve("bus 123"))
        vectors = store.vectors
        vectors.embed = lambda batch: [[0.3, 0.5, 0.2] * 256 for _ in batch]
        texts = {str(i): str(i) for i in range(500)}
        bench("Warm synthetic 500 x 768 vectors",
              lambda: vectors.rank("memory", "query", texts, [1] * 500))
        bench("Construct and load populated cache", lambda: main.embeddings.VectorIndex(directory).file, 5)
        window.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home, patch.dict(
        os.environ, HOME=home, USERPROFILE=home, LOCALAGENT_NO_BOOTSTRAP="1",
        QT_QPA_PLATFORM="offscreen"
    ):
        run(Path(home))
