import os, platform, shutil, ssl, struct, subprocess, sys, sysconfig, zipfile, zlib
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

    PyInstaller does not carry dist-info license files into the
    bundle, so collect them explicitly; THIRD_PARTY_NOTICES.md
    maps each package to its license.  PySide6/shiboken6 wheels
    ship no license file, so the repository's full LGPL-3.0 and
    GPL-3.0 texts are copied instead.  A missing runtime package
    or license text fails the build: silently shipping an
    incomplete notices bundle is a compliance defect.
    """
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    copied = []
    for source in sorted(Path("licenses").glob("*.txt")):
        target = directory / source.name
        shutil.copyfile(source, target)
        copied.append(target.name)
    if not {"LGPL-3.0.txt", "GPL-3.0.txt"} <= set(copied):
        raise RuntimeError("Missing LGPL/GPL license texts in licenses/")
    for name in RUNTIME_DEPS:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            raise RuntimeError(f"Runtime dependency not installed: {name}")
        found = []
        for entry in dist.files or ():
            leaf = Path(str(entry)).name.lower()
            if "licen" in leaf or "copying" in leaf or "notice" in leaf:
                source = Path(dist.locate_file(entry))
                if source.is_file():
                    target = directory / f"{name}-{Path(str(entry)).name}"
                    shutil.copyfile(source, target)
                    found.append(target.name)
        if not found and name not in ("PySide6-Essentials", "shiboken6"):
            raise RuntimeError(f"No license text found for {name}")
        copied.extend(found)
    # CPython itself: the frozen bundle embeds the interpreter, so
    # its full PSF license text ships too (round-4 audit found only
    # a link).  Fail the build rather than ship without it.
    candidates = [Path(sys.base_prefix) / "LICENSE.txt",
                  Path(sysconfig.get_path("stdlib")) / "LICENSE.txt",
                  Path(sys.base_prefix) / "LICENSE"]
    source = next((c for c in candidates if c.is_file()), None)
    if source is None:
        raise RuntimeError("CPython LICENSE.txt not found")
    shutil.copyfile(source, directory / "CPython-LICENSE.txt")
    copied.append("CPython-LICENSE.txt")
    # Component inventory with the exact versions in this build
    # (interpreter, OpenSSL, runtime deps), so the bundle carries
    # more than a static table.  PyInstaller's bootloader may embed
    # setuptools-vendored helpers (backports.tarfile, jaraco.*,
    # more_itertools, tomli, wheel, packaging); they are listed in
    # THIRD_PARTY_NOTICES.md with their licenses.
    lines = [f"python {platform.python_version()}",
             f"openssl {ssl.OPENSSL_VERSION}"]
    for name in RUNTIME_DEPS:
        lines.append(f"{name} {metadata.version(name)}")
    (directory / "COMPONENTS.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf8")
    copied.append("COMPONENTS.txt")
    return copied


def package_onedir(bundle=Path("dist/LocalAgent")):
    """Place notices beside the EXE and zip the replaceable bundle.

    Onedir (not onefile) keeps Qt/PySide6 libraries as ordinary
    files under _internal/, so a user can replace them with a
    compatible LGPL build as the license requires.
    """
    if not bundle.is_dir():
        raise RuntimeError(f"Missing onedir bundle: {bundle}")
    shutil.copyfile("LICENSE", bundle / "LICENSE")
    shutil.copyfile("THIRD_PARTY_NOTICES.md",
                    bundle / "THIRD_PARTY_NOTICES.md")
    licenses = bundle / "licenses"
    if licenses.exists():
        shutil.rmtree(licenses)
    shutil.copytree("build/licenses", licenses)
    archive = Path("dist/LocalAgent-Windows-x64.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                zf.write(path, Path("LocalAgent") / path.relative_to(bundle))
    return archive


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
            "--onedir",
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
    bundle = Path("dist") / name
    exe = bundle / (name + ".exe" if sys.platform == "win32" else name)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([str(exe), "--smoke"], timeout=90, env=env, capture_output=True, text=True)
    print(result.stdout[-2000:], result.stderr[-2000:])
    if result.returncode:
        print("::error::EXE smoke failed", result.returncode, (result.stdout + result.stderr)[-1500:].replace("\n", " | "))
        raise SystemExit(result.returncode)
    archive = package_onedir(bundle)
    print(f"Packaged {archive} ({archive.stat().st_size} bytes)")
