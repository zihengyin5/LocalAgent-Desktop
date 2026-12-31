# Roadmap

## Released · v0.1.0

Local Ollama chat, conversation history, manual text attachments, calculator approval and portable Windows builds.

## Released · v0.2.0

- Detect the local service, guide setup and recover interrupted model pulls.
- Display resource usage and offer a model estimate using available memory.
- Render completed replies with Markdown and syntax highlighting.
- Exercise download failure paths and packaged rendering in CI.

## Candidates for future review

- Evaluate AMD, Intel and Apple telemetry with physical hardware and platform-specific tests.
- Investigate encrypted history and OS key storage, including backup recovery.
- Evaluate Windows code signing and accessible navigation with screen readers.

These candidates have no scheduled release dates. Priorities depend on reproducible issues and maintainer review.

## In development · v0.5.0

See [remaining work and risks](docs/remaining-and-risks.md) for verification status and open decisions.

- Local memory, rolling user excerpts, folder search, reusable skills and per-chat checklists. Optional hybrid retrieval uses a bounded local cache and falls back to TF-IDF.
- Approved public HTTPS search/fetch and trusted stdio MCP servers. Four tool rounds per turn. Planning stays manual.
- Windows desktop preview with separate opt-in, dry run, registered launches, browser and folder actions, clipboard, window focus, and restricted Notepad input and vision clicks.

## Acceptance before release

- Run the Qt and packaged Windows smoke suites. Verify real protocol handlers and shortcuts, Notepad versions, editor capture, high DPI, foreground restrictions, F8, denial and cancellation.
- Compare hybrid and lexical recall on a fixed set of 20 paraphrases with a local model. Measure first-index time and cache performance. Verify fallback while offline and removal after deletion.
- Check live provider markup and trusted MCP interoperability. Review private data in history, configuration and cache. General screen automation, autonomous background tasks and generative summaries remain outside the current build.
