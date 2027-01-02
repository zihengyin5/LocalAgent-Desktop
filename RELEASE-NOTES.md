# LocalAgent Desktop v0.6.0 (superseded draft — not released)

**Unpublished and superseded.** v0.6.0 was never released; development
continued as v1.0 in this tree (also unpublished — see the
[changelog](CHANGELOG.md) "Unreleased" section). This file is kept as the
record of the v0.6.0 documentation/CI/performance work and is **not** the
release notes for any published build.
At that stage `version.py` read `0.6.0`; it has since been bumped to `1.0.0` in the unpublished v1.0 development tree. The
[latest public release](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest)
is still v0.5.1 (see [RELEASE-v0.5.1.md](RELEASE-v0.5.1.md)); v0.5.0 notes
are in the [changelog](CHANGELOG.md). This draft provides no executable or
release checksum. Review the [changelog](CHANGELOG.md) and
[open acceptance checks](docs/remaining-and-risks.md) before packaging.

> Scope note: the entries below cover the documentation, CI, performance
> tooling and fixes recorded in the changelog for this tree. Feature entries
> from parallel work must be added here and to the changelog before release
> rather than reconstructed afterwards — until then this list is not a
> complete description of what the superseded v0.6.0 draft contained.

## Changes recorded so far

- **Documentation** — all three READMEs (English, 简体中文, 日本語) state the
  same version status and carry the same install tutorial (portable onedir ZIP with
  checksum and SmartScreen guidance, or from source), troubleshooting table
  and objective comparison with LM Studio, Open WebUI and the Ollama CLI.
  Screenshot provenance is labelled: `docs-screenshot.png` (English dark
  theme, from `shot2.py`), `screenshot-light.png` (same synthetic
  conversation in the light theme, from `shot3.py`) and
  `screenshot-main.png` (Chinese empty state, from `shot.py`) are offscreen
  captures with synthetic data, not real-PC photos.
  Added an architecture diagram and a
  [Windows code-signing evaluation](docs/signing.md); the build remains
  unsigned.
- **CI and supply chain** — `pip-audit` against the pinned
  `requirements.txt`, a coverage job (a `fail_under` ratchet gate in
  `.coveragerc` was added later, during v1.0 development), weekly
  Dependabot for pip and GitHub Actions, and issue/pull-request templates.
- **Performance tooling** — `benchmark.py` gained `--repeats`, `--json`
  output and min/median/p95/max reporting with environment metadata. It
  remains synthetic and offscreen; it does not measure model inference.
- **Fixes** — the sidebar footer update button uses a short label
  (`Updates · v0.6.0` / `更新 · v0.6.0`) with the full "Check for updates"
  wording in its tooltip, so the version is no longer clipped in any UI
  language. `shot.py` pins the UI language instead of following the host
  locale; both documentation screenshots were regenerated offscreen at
  1280×800 with synthetic data.

## Local verification (2027-01-01)

Python 3.12.3 on Linux (x86_64), PySide6 6.12.1, Qt offscreen.
`python -m unittest discover` ran 319 tests: 318 passed, 1 skipped (live
Ollama). Synthetic benchmark medians and method are in the
[changelog](CHANGELOG.md). These exclude model inference, network latency
and Windows composition and are not Windows or real-device evidence.
Windows acceptance remains open — see
[remaining work and risks](docs/remaining-and-risks.md).

## Upgrade and privacy

Keep backups of `~/.localagent-desktop` private. Memory is enabled by
default; hybrid retrieval and model tools are off by default. Clearing
memory leaves chat history and file vectors intact.

- Check the size of existing history before upgrading. Oversized, linked or
  invalid history opens with saving disabled; each JSON file is capped at
  32 MiB and no automatic truncation or archive is provided.
- Ollama's loopback API (`127.0.0.1:11434`) remains unauthenticated. Model
  checks rely on the responding service reporting accurate metadata; a
  local impostor can lie.
- Chats, sent file excerpts, tool history, memories and MCP environment
  values are DPAPI-encrypted at rest on Windows (plaintext JSON on other
  platforms). Conversation deletion cannot erase backups.
  MCP servers run with your user privileges and can access files and the
  network. Avoid storing secrets in chat or server configuration.
- Browsers handle their own DNS and redirects. Windows controls protocol
  handlers and shortcut targets, which can change after approval. Review
  each launch.
- LocalAgent Windows builds remain unsigned. The Ollama signature check
  applies only to the engine and installer. See the
  [security policy](SECURITY.md) for limitations.

## Unsigned Windows build (no code-signing certificate)

The Windows target is a portable, unsigned PyInstaller build. Windows
SmartScreen may show "Windows protected your PC" / unknown publisher on
first run. This is expected for unsigned builds and is not by itself a
malware verdict, but only proceed if you downloaded from the official
GitHub release and the SHA-256 in SHA256SUMS.txt matches
`Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256`. Do not bypass
SmartScreen for copies from any other source. To uninstall the client,
close it and delete the unzipped LocalAgent folder. The profile and Ollama models remain until
removed separately.

## Known issues

- Unsigned build: SmartScreen warning as above; some antivirus tools may
  flag one-file PyInstaller binaries heuristically.
- Visual desktop clicks are experimental and restricted to a verified
  Notepad editor; accuracy on physical Windows is still being validated.
- Embedding retrieval quality depends on the local nomic-embed-text model;
  without it, search falls back to TF-IDF.
- Profile, memory and MCP configuration are DPAPI-encrypted at rest on
  Windows; on other platforms they are plaintext JSON with owner-only
  permissions, and there is no portable encrypted backup yet.
- Ollama's loopback API is unauthenticated; use a trusted machine/account.
- No Japanese-UI screenshot yet: the Japanese README shows the English
  capture, labelled as such.
