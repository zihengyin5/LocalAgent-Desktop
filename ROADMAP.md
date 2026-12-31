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

## In development · local agent

- Long-term local memory (extract, recall, edit/delete/disable), conversation summaries.
- User-chosen folder knowledge search with snippets; reusable prompt skills; plan checklists.
- Limits: extraction/retrieval are deterministic local rules (no embeddings yet); summaries are extractive.
- Web search/fetch (opt-in, SSRF-guarded) and MCP stdio tools (opt-in, per-call approval), multi-round tool loop capped at 4.
- Not yet: embedding retrieval, generative summaries, desktop control, autonomous background tasks, code signing.
