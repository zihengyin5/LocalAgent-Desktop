## What and why

<!-- The user problem and the change. Link the issue if there is one. -->

## Verification

- [ ] `python -m pip check`
- [ ] `python -m unittest discover -s . -p 'test_*.py'` (note OS, Python, skips)
- [ ] UI checked in English / 简体中文 / 日本語 (if UI changed)
- [ ] Startup with Ollama stopped, then started (if connection/setup changed)
- [ ] Windows build + packaged smoke test (if packaging changed)
- [ ] `python benchmark.py --json` output attached (if claiming a perf change)
- [ ] Screenshots/logs redacted; no chat history, keys or personal files

## Notes

<!-- Remaining limitations, follow-ups, and anything not verified.
     If this touches .github/workflows/: those changes are local until pushed
     with workflow permission — state whether CI actually ran the new
     definition. Releases and merges are the maintainer's call. -->
