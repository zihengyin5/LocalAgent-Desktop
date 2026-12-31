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

## Local quality checks

Use `QT_QPA_PLATFORM=offscreen` for headless Qt. Run `python shot.py` and `python shot2.py` to regenerate the synthetic captures. Both scripts use a temporary profile with service startup disabled. Do not substitute personal screenshots. Run `python benchmark.py` for synthetic medians. Compare runs on the same machine, interpreter, Qt backend, scaling and power settings. Keep timing assertions out of unit tests.

Review upgrades to the pinned Python packages and their dependencies together. Run `python -m pip check`, the suite and both source and packaged smoke tests before adopting them. Match action commit IDs to upstream release tags and review changes before updating. CI has read-only repository access and no publishing job.

See the [architecture](docs/architecture.md) and [release checklist](docs/remaining-and-risks.md).
