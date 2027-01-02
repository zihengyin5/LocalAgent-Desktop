# Contributing to LocalAgent Desktop

Start from the latest main branch and use a topic branch. For broad changes, describe the user problem in an issue first. Report security issues privately using [SECURITY.md](SECURITY.md).

## Development

Use Python 3.12 and a fresh virtual environment. Activate it before running the commands below. See the [README](README.md) for Linux libraries.

```sh
python -m venv .venv
# PowerShell
.venv\Scripts\Activate.ps1
# bash or zsh
# source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s . -p 'test_*.py'
python main.py --smoke
```

Tests use an ephemeral loopback port. For the optional real chat test, start Ollama and set LOCALAGENT_TEST_MODEL to a downloaded local model. Use a test account when manually checking history. Back up chat.json first.

## Review checklist

- Add regression tests and check the UI in English, Chinese and Japanese.
- Try startup with Ollama stopped, then start it and retry. Cancel a pull and check that controls recover.
- On Windows run `python -m pip install "pyinstaller==6.20.0"` and `python build.py`. The build runs the packaged smoke test.
- Describe the change, test environment and remaining limitations. Redact screenshots and logs. Check Git author metadata before pushing.
- Keep the MIT license and submit a pull request for maintainer review. Leave merges and releases to the maintainer.

## Coverage and dependency scanning

CI runs both; you can reproduce them locally in the same virtual environment. The coverage command below is CI's exact invocation (`--source`/`--omit` included — omitting them measures the test files themselves and inflates the number; on Windows PowerShell set `$env:QT_QPA_PLATFORM='offscreen'` first and drop the prefix):

```sh
python -m pip install --require-hashes -r requirements.txt "pip-audit==2.10.1"
QT_QPA_PLATFORM=offscreen python -m coverage run --source=. --omit="test_*.py,shot*.py,benchmark.py,build.py,qt_test_support.py" -m unittest discover -s . -p 'test_*.py'
python -m coverage report -m
python -m coverage xml -o coverage.xml
python -m pip_audit -r requirements.txt
```

The coverage job enforces the `fail_under` gate in `.coveragerc` (currently
90) as a ratchet: raise it as coverage improves, never lower it to make a run
pass, and note any deliberate drop in the PR with the recorded baseline. Do not
chase 100%: Windows-only and interactive paths are verified on a real PC, not
by mocking them into coverage. The one carve-out is guard/decision logic
(path-traversal, protected-app and clipboard-size checks in `win_desktop.py`,
backdrop clearing in `glass.py`): those are unit-tested with the OS boundary
faked because a real PC cannot systematically exercise the rejection paths,
and they do not substitute for real-PC verification of the Win32 behavior
itself. The 90 gate holds even with `win_desktop.py` counted as uncovered. `pip-audit` findings are fixed by reviewing and
bumping the pin in `requirements.txt` (with the suite green), never by adding
ignore flags without a linked advisory and a maintainer decision. Dependabot
PRs follow the same rule and must keep GitHub Actions pinned by commit SHA.

Note on workflow files: the GitHub App used to push this repository lacks
workflow permission, so changes under `.github/workflows/` are local until
pushed through a route that has it. Say so in the PR description instead of
assuming CI ran the new definition.

## Local quality checks

Use `QT_QPA_PLATFORM=offscreen` for headless Qt. Run `python shot.py` and `python shot2.py` to regenerate the synthetic captures. Both scripts use a temporary profile with service startup disabled. Do not substitute personal screenshots. Run `python benchmark.py` for synthetic medians (`--repeats N`, `--json` for machine-readable min/median/p95/max plus environment metadata). Compare runs on the same machine, interpreter, Qt backend, scaling and power settings, and paste the JSON into the PR when claiming a performance change. Keep timing assertions out of unit tests.

Review upgrades to the pinned Python packages and their dependencies together. Run `python -m pip check`, the suite and both source and packaged smoke tests before adopting them. Match action commit IDs to upstream release tags and review changes before updating. CI is read-only except for the publish job, which runs only on a maintainer-pushed `vMAJOR.MINOR.PATCH` tag, requires the tag to match `version.py` and a finalized `RELEASE-<tag>.md`, and creates a draft release for maintainer review — branch pushes, PRs and manual dispatch never publish.

See the [architecture](docs/architecture.md) and [release checklist](docs/remaining-and-risks.md).
