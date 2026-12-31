import os, struct, subprocess, sys, zlib
from pathlib import Path


def fallback_icon(path):
    """Write a PNG-embedded .ico (dark tile, teal disc) with only the stdlib."""
    size = 64
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            dx, dy = x - 31.5, y - 31.5
            if dx * dx + dy * dy <= 24 * 24:
                row += bytes((103, 241, 219, 255))
            elif 4 <= x < 60 and 4 <= y < 60:
                row += bytes((10, 18, 48, 255))
            else:
                row += bytes((0, 0, 0, 0))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack(
        "<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22
    ) + png
    Path(path).write_bytes(ico)
    return path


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
            "app.ico" if Path("app.ico").exists() else fallback_icon("build-icon.ico"),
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
