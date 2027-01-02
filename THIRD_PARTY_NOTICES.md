# Third-party notices

LocalAgent Desktop is MIT licensed (see LICENSE). Runtime dependencies,
pinned in `requirements.txt`:

| Package | License |
|---|---|
| PySide6-Essentials / Qt | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only (PySide6 also offers commercial licensing) |
| shiboken6 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| requests | Apache-2.0 |
| urllib3 | MIT |
| certifi | MPL-2.0 |
| charset-normalizer | MIT |
| idna | BSD-3-Clause |
| psutil | BSD-3-Clause |
| markdown-it-py | MIT |
| mdurl | MIT |
| Pygments | BSD-2-Clause |

License expressions above are taken from each installed distribution's
metadata; the full license texts ship inside the respective packages and
must be preserved when redistributing a build that bundles them (the
PyInstaller onedir bundle does). Qt/PySide6 under LGPL additionally
requires that users can replace the Qt libraries: the Windows download
is therefore a ZIP of the onedir bundle, never a single-file EXE, and
the Qt/PySide6 libraries stay as ordinary replaceable files under
`LocalAgent/_internal/`.

Build-time only: PyInstaller (GPL-2.0 with bootloader exception permitting
distribution of frozen applications). Its bootloader may embed
setuptools-vendored helpers; if present in a bundle they are:
setuptools (MIT), packaging (Apache-2.0 OR BSD-2-Clause), wheel (MIT),
jaraco.context / jaraco.functools / jaraco.text (MIT),
more-itertools (MIT), tomli (MIT) and backports.tarfile (MIT).
Their license texts are the MIT/Apache/BSD texts of those projects
(https://github.com/pypa/setuptools/blob/main/LICENSE and each
project's repository); `licenses/COMPONENTS.txt` in the bundle
records the exact Python, OpenSSL and runtime-dependency versions
of that build, and `licenses/CPython-LICENSE.txt` is the full
CPython PSF license text.

CI/development only (not shipped): coverage.py (Apache-2.0), pip-audit
(Apache-2.0).

Ollama and model weights are separate downloads under their own licenses;
they are not bundled in the LocalAgent ZIP.

Pinned versions (requirements.txt): PySide6-Essentials/shiboken6 6.12.1,
requests 2.34.2, urllib3 2.8.1, certifi 2026.11.20,
charset-normalizer 3.5.3, idna 3.22, psutil 7.2.2, markdown-it-py 4.4.0,
mdurl 0.1.2, Pygments 2.21.1. The build bundles this file plus the
installed packages' license texts under `licenses/` (see
`build.collect_licenses`); PySide6/shiboken6 wheels contain no license
file, so for Qt we elect the LGPL-3.0-only option and ship the full
LGPL-3.0 and GPL-3.0 texts as `licenses/LGPL-3.0.txt` and
`licenses/GPL-3.0.txt` (also at
https://www.gnu.org/licenses/lgpl-3.0.html and
https://www.gnu.org/licenses/gpl-3.0.html). The corresponding
Qt 6.12.1 source is at
https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/
(and the `single/` all-in-one package); the PySide6/shiboken6 6.12.1
source is at https://download.qt.io/official_releases/QtForPython/pyside6/
and https://code.qt.io/cgit/pyside/pyside-setup.git/ (tag v6.12.1).
Qt itself bundles third-party components (for example ICU, PCRE2,
HarfBuzz, FreeType, libpng and zlib) under their own permissive
licenses, documented in the Qt source tree; the exact DLL inventory
of a Windows bundle is whatever PyInstaller placed under
`LocalAgent/_internal/` in that build.
Certifi is MPL-2.0; its source is at https://github.com/certifi/python-certifi.
The frozen EXE also embeds the CPython runtime (PSF License 2.0;
full text in `licenses/CPython-LICENSE.txt`, also
https://docs.python.org/3/license.html), OpenSSL (Apache-2.0,
https://www.openssl.org/source/license.html) and, on Windows, the
Microsoft Visual C++ runtime under Microsoft's redistributable terms.
Replacing Qt: unzip the bundle, replace the Qt/PySide6 library files
under `LocalAgent/_internal/` with a compatible LGPL build of the same
version, and keep `LICENSE`, this file and `licenses/` with the bundle.
You may reverse-engineer the application solely to debug a modified
Qt library used with it, as the LGPL permits.
Do not move `LocalAgent.exe` out of its folder; it needs `_internal/`.
