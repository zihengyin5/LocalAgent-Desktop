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
PyInstaller EXE does). Qt/PySide6 under LGPL additionally requires that
users can replace the Qt libraries; a single-file build makes that harder,
which is one reason the source distribution is the reference form.

Build-time only: PyInstaller (GPL-2.0 with bootloader exception permitting
distribution of frozen applications).

CI/development only (not shipped): coverage.py (Apache-2.0), pip-audit
(Apache-2.0).

Ollama and model weights are separate downloads under their own licenses;
they are not bundled in LocalAgent.exe.
