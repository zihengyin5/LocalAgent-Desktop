# Security policy

Security fixes currently target the latest release and main. Include the affected tag or commit when reporting an issue.

| Version | Supported |
| --- | --- |
| Latest public release (v0.5.1) | Yes |
| `main` / development tree (v1.0 in development, unpublished; `version.py` remains 0.6.0) | Best effort; report against the exact commit |
| Older releases | No; upgrade first, then re-report if it persists |

## Private reports

Use GitHub’s **Report a vulnerability** option under Security if available. If unavailable, open a public issue asking the maintainer for a private reporting channel. Keep technical details private until a channel is confirmed. Include a minimal reproduction using synthetic data, operating system, Ollama version, impact and any suggested fix. Never include access tokens, personal files or raw chat history.

## Trust boundaries

See the [remaining work and risk register](docs/remaining-and-risks.md) for the development tree's static evidence and outstanding acceptance checks.

- Ollama at `127.0.0.1:11434` is **unauthenticated**. The app checks installed model metadata for chat, embeddings and vision and rejects known cloud models. A different local process can impersonate Ollama, misreport metadata or change a model after the check. Use a trusted machine and account. Downloads require network access.
- Windows setup requires a valid Ollama Inc. Authenticode signature on the downloaded installer and any discovered `ollama.exe` it starts. This check cannot authenticate a service already listening on loopback or prevent every file replacement between verification and launch.
- The profile at `~/.localagent-desktop` stores chats, sent file excerpts, tool history, memories and cached vectors encrypted at rest with per-user Windows DPAPI (purpose-bound v2 envelopes; legacy plaintext/v1 files are read once and re-encrypted on next write). On non-Windows platforms the same files are plaintext JSON with owner-only permissions — DPAPI is Windows-only and there is no portable passphrase backup yet, so a DPAPI profile cannot be recovered on another machine or user account. Deleting a conversation removes memories with that conversation ID and prunes their cached vectors. History and memory are separate writes, so a crash or disk error can interrupt deletion. Check Memory if deletion fails. Copies in other chats, backups and filesystem recovery data can remain.
- Treat model output as untrusted. HTML and automatic resource loading are disabled. Memory, imported files, websites and tools can carry hostile instructions. Review every call, including its arguments and recipient. Never approve sharing credentials. Filters cannot recognize every secret.
- Web fetch validates and pins public HTTPS destinations. A separate browser controls its own DNS, redirects and authentication and can reach destinations outside those restrictions.
- Windows launch approvals show the shortcut path or protocol and, when available, the registered handler path. LocalAgent checks for changes to the resolved path and reported handler after approval. Windows interprets shortcut targets and arguments and chooses the handler at launch. The final program can still change. Decline unfamiliar associations. Desktop input is limited to a Notepad editor. Hold F8 on Windows to stop pending work.
- **MCP programs run with your user privileges**, including during testing and discovery. They can read files, launch programs and use the network independently of tool approvals. Argument and environment restrictions cover common injection mechanisms only. On Windows the server is created suspended (`CREATE_SUSPENDED`), placed in a Job Object (kill-on-close, 32 processes, 2 GiB job memory) before its primary thread is resumed, and startup fails closed — the suspended process is killed — if the limits cannot be applied or the resume does not succeed, so the server does not run or spawn children before assignment completes. That is resource limiting, not a sandbox: once resumed the server still runs with your privileges. The suspended-start path is mock-tested and exercised on Windows CI, but has not yet been verified on a real Windows desktop with a live MCP server. Process group and tree cleanup is best effort. Detached processes may survive.
- MCP startup checks the resolved program, working directory, configured arguments and environment against the review. It also checks file metadata for recognized script paths. Module loading, dependencies and file changes after the check remain outside this protection.
- MCP arguments and environment values in `mcp.json` are DPAPI-encrypted at rest on Windows (plaintext JSON elsewhere, see above), but the server receives them in cleartext at launch. Startup approvals show environment keys and mask likely secrets in arguments. Masking can miss secrets and does not change what the server receives. Avoid credentials in arguments and configuration. Review the executable, script, working directory and environment before approval.
- LocalAgent Windows builds are **unsigned**. Check downloads against the checksum from the official release and verify the source of that checksum. PR artifacts are for testing only. Signing routes are evaluated in [docs/signing.md](docs/signing.md); until one is adopted and a signed build is published, treat any claim of a signed LocalAgent build as unverified.

## Input and output handling

The shared JSON decoder rejects repeated keys, non-finite numbers and invalid UTF-8 or surrogate escapes. It covers saved files, local service responses, streamed records, nested tool and vision JSON, and MCP responses. An invalid record fails that operation. A failed transfer can leave partial data in Ollama.

Manual attachments reject parent traversal, network share paths, alternate streams, hard links, symlinks and reparse points. Search rechecks files before reading them. A local path can still point to a mounted or synchronized volume. Review drafts before sending. Keeping an imported excerpt in the undo history can keep the draft marked as file data even after editing.

Approved searches can contact DuckDuckGo and Bing. Search redirects stay within each provider's domain. An approved generic fetch may follow redirects to other public HTTPS hosts. DNS, TLS and operating system calls may delay cancellation. External results are untrusted and suspected credentials can cause a result to be withheld. Copying an answer places its contents on the operating system clipboard, which may have history or synchronization enabled.

## Build and release

The desktop workflow uses read-only repository permissions, disables persisted checkout credentials and pins actions by commit. It does not publish a release. Python version pins constrain resolution without authenticating wheel contents. Review provenance and scan artifacts before distribution.

Dependency hygiene in CI (local workflow definitions; they take effect upstream only once pushed with workflow permission):

- `pip-audit` scans the pinned `requirements.txt` against the PyPI advisory database on every push/PR and weekly on a schedule, so a newly disclosed vulnerability in an unchanged pin still surfaces. A finding fails the audit job; it does not auto-upgrade anything — a maintainer reviews and bumps the pin deliberately.
- Dependabot opens weekly update PRs for pip pins and for the pinned GitHub Actions. Merging one still requires the full test suite and `pip check` to pass; action updates must keep the commit-SHA pinning style.
- Coverage is gated by `fail_under` in `.coveragerc` (ratchet: raise it as coverage improves, never lower it to pass); see CONTRIBUTING. Coverage numbers say nothing about the Windows-only paths that CI cannot execute.
- None of this authenticates wheel contents or the built EXE. Hash-pinning (`--require-hashes`) and code signing remain open hardening items, tracked in [docs/signing.md](docs/signing.md) and the risk register.
