import os, shutil, struct, subprocess, sys, zlib
from importlib import metadata
from pathlib import Path
from version import __version__


def windows_version_file(directory=Path("build")):
    """Write PyInstaller's Windows version resource into the build directory."""
    parts = tuple(map(int, __version__.split(".")))
    if len(parts) != 3 or not all(0 <= n <= 65535 for n in parts):
        raise ValueError("Expected three 16-bit version fields")
    numeric = parts + (0,)
    path = directory / "LocalAgent-version.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numeric}, prodvers={numeric},
                      mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'LocalAgent Desktop'),
            StringStruct('FileVersion', '{__version__}'),
            StringStruct('InternalName', 'LocalAgent'),
            StringStruct('OriginalFilename', 'LocalAgent.exe'),
            StringStruct('ProductName', 'LocalAgent Desktop'),
            StringStruct('ProductVersion', '{__version__}')
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])
    ])
""", encoding="utf8")
    return str(path.resolve())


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


RUNTIME_DEPS = ("PySide6-Essentials", "shiboken6", "requests", "urllib3",
                "certifi", "charset-normalizer", "idna", "psutil",
                "markdown-it-py", "mdurl", "Pygments")


def collect_licenses(directory=Path("build/licenses")):
    """Copy installed runtime deps' license texts for bundling.

    PyInstaller does not carry dist-info license files into the EXE,
    so collect them explicitly; THIRD_PARTY_NOTICES.md (bundled
    alongside) maps each package to its license. PySide6/shiboken6
    wheels ship no license file; their LGPL/GPL terms and source
    offer are stated in the notices instead.
    """
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    copied = []
    for name in RUNTIME_DEPS:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        for entry in dist.files or ():
            leaf = Path(str(entry)).name.lower()
            if "licen" in leaf or "copying" in leaf or "notice" in leaf:
                source = Path(dist.locate_file(entry))
                if source.is_file():
                    target = directory / f"{name}-{Path(str(entry)).name}"
                    shutil.copyfile(source, target)
                    copied.append(target.name)
    return copied


if __name__ == "__main__":
    name = "LocalAgent"
    collect_licenses()
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--windowed",
            "--onefile",
            *(["--version-file", windows_version_file()] if sys.platform == "win32" else []),
            "--name",
            name,
            "--icon",
            "app.ico" if Path("app.ico").exists() else fallback_icon("build-icon.ico"),
            "--add-data",
            f"LICENSE{os.pathsep}.",
            "--add-data",
            f"THIRD_PARTY_NOTICES.md{os.pathsep}.",
            "--add-data",
            f"build/licenses{os.pathsep}licenses",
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
