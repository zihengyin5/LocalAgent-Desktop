# Roadmap

Version status: **0.6.0 development is complete and awaiting release
(unpublished)**; `version.py` reads `0.6.0`. The latest public release is
v0.5.1. Dates are not promised for any item
below; priorities depend on reproducible issues and maintainer review.

## Released · v0.1.0

Local Ollama chat, conversation history, manual text attachments, calculator approval and portable Windows builds.

## Released · v0.2.0

- Detect the local service, guide setup and recover interrupted model pulls.
- Display resource usage and offer a model estimate using available memory.
- Render completed replies with Markdown and syntax highlighting.
- Exercise download failure paths and packaged rendering in CI.

## Released · v0.5.0

- Local memory, rolling user excerpts, folder search, reusable skills and per-chat checklists. Optional hybrid retrieval uses a bounded local cache and falls back to TF-IDF.
- Approved public HTTPS search/fetch and trusted stdio MCP servers. Four tool rounds per turn. Planning stays manual.
- Windows desktop preview with separate opt-in, dry run, registered launches, browser and folder actions, clipboard, window focus, and restricted Notepad input and vision clicks.
- Native/painted glass themes, trilingual UI, model catalog, in-app update check with digest verification, unsigned portable EXE.

## Released · v0.5.1

Latest public release: liquid-glass settings panel, smoother scrolling, model catalog updated to 39 models, minimum window height fixed for 800×600. See [RELEASE-v0.5.1.md](RELEASE-v0.5.1.md).

See [remaining work and risks](docs/remaining-and-risks.md) for verification status and open decisions carried into 0.6.0.

## Development complete, awaiting release · v0.6.0

- Documentation: consistent version status in all three READMEs, install tutorial, troubleshooting, objective comparison table, screenshot provenance, architecture diagram, [signing evaluation](docs/signing.md).
- CI: dependency vulnerability scanning (`pip-audit`), coverage reporting, Dependabot for pip and Actions, issue/PR templates. Workflow changes are local until pushed with workflow permission.
- Performance: `benchmark.py` JSON output with min/median/p95/max and environment metadata for comparable synthetic runs.
- Feature and fix work from parallel development lands here as it is verified; this list is not a promise that any specific item ships.

## Candidates for future review

- Windows code signing (route evaluated in [docs/signing.md](docs/signing.md); no certificate purchased, build remains unsigned until then).
- Evaluate AMD, Intel and Apple telemetry with physical hardware and platform-specific tests.
- Investigate encrypted history and OS key storage, including backup recovery.
- Accessible navigation with screen readers; packaged builds beyond Windows x64.

These candidates have no scheduled release dates.

## Acceptance before release

- Run the Qt and packaged Windows smoke suites. Verify real protocol handlers and shortcuts, Notepad versions, editor capture, high DPI, foreground restrictions, F8, denial and cancellation.
- Compare hybrid and lexical recall on a fixed set of 20 paraphrases with a local model. Measure first-index time and cache performance. Verify fallback while offline and removal after deletion.
- Check live provider markup and trusted MCP interoperability. Review private data in history, configuration and cache. General screen automation, autonomous background tasks and generative summaries remain outside the current build.
- Confirm `version.py` matches the release version (already `0.6.0` in this tree), finalise the changelog and release-notes headings with the release date, regenerate screenshots if the UI changed, and compute checksums after any signing step.
