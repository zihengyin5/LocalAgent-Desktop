"""Offscreen captures using an empty profile and synthetic telemetry."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def capture(filename, messages=None):
    root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="localagent-shot-") as home, patch.dict(
        os.environ, HOME=home, USERPROFILE=home, LOCALAGENT_NO_BOOTSTRAP="1",
        QT_QPA_PLATFORM="offscreen"
    ), patch.object(sys, "path", [str(root), str(root / ".deps"), *sys.path]):
        # The profile paths are computed at import time.
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        import main

        stats = dict(cpu="Demo CPU", ram=16.0, available=9.2, ram_percent=42.0,
                     cpu_percent=8.0, gpu_percent=23, free_vram=6.1, gpu="Demo GPU", vram=8.0)
        app = QApplication.instance() or QApplication([])
        profile = Path(home) / ".localagent-desktop" / "chat.json"
        with patch.object(main, "STORE", profile), patch.object(main.core, "hardware", return_value=stats), \
                patch.object(main.Services, "start"):
            window = main.Window()
            window.resize(1280, 800)
            # Pin the language: the docs pair an English conversation shot
            # (shot2.py) with a Chinese empty-state shot (shot.py), and the
            # app default follows the host locale.
            window.lang.setCurrentText("English" if messages else "中文")
            if messages:
                window.messages.extend(messages)
                window.render()
            window.connection(True)
            window.hasLocalModels = True
            window.updatePlaceholder()
            window.show()
            window.prompt.setFocus()

            def grab():
                saved = window.grab().save(str(root / filename))
                app.exit(0 if saved else 1)

            QTimer.singleShot(350, grab)
            result = app.exec()
            window.close()
            if result:
                raise RuntimeError("Could not save screenshot")
            print("saved")


if __name__ == "__main__":
    capture("screenshot-main.png")
