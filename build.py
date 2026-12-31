import os, subprocess, sys
from pathlib import Path

if __name__ == "__main__":
    name = "LocalAgent"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--windowed",
            "--onefile",
            "--name",
            name,
            "--icon",
            "app.ico",
            "--add-data",
            f"LICENSE{os.pathsep}.",
            "main.py",
        ],
        capture_output=True, text=True,
    )
    print(built.stdout[-2000:], built.stderr[-2000:])
    if built.returncode:
        print('::error::PyInstaller failed', built.returncode, (built.stdout + built.stderr)[-1500:].replace(chr(10), ' | '))
        raise SystemExit(built.returncode)
    exe = Path("dist") / (name + ".exe" if sys.platform == "win32" else name)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([str(exe), "--smoke"], timeout=90, env=env, capture_output=True, text=True)
    print(result.stdout[-2000:], result.stderr[-2000:])
    if result.returncode:
        print("::error::EXE smoke failed", result.returncode, (result.stdout + result.stderr)[-1500:].replace("\n", " | "))
    raise SystemExit(result.returncode)
