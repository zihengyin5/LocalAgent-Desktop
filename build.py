import subprocess, sys
from pathlib import Path

if __name__ == "__main__":
    name = "LocalAgent"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--windowed",
            "--onefile",
            *[f"--hidden-import={module}" for module in (
                "storage", "memory", "skills", "knowledge", "panels"
            )],
            "--name",
            name,
            "--icon",
            "app.ico",
            "--add-data",
            "LICENSE:.",
            "main.py",
        ],
        check=True,
    )
    exe = Path("dist") / (name + ".exe" if sys.platform == "win32" else name)
    subprocess.run([str(exe), "--smoke"], check=True, timeout=90)
