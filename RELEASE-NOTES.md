# LocalAgent Desktop v0.5.0

Local-first personal AI agent for Windows, powered by Ollama. Liquid-glass UI, long-term memory, hybrid embedding search, local knowledge base, task plans, skills, web tools, MCP and guarded desktop tools — all with per-action approval. Download `LocalAgent.exe` below and verify it against `SHA256SUMS.txt`.

## Changes

- Qt application metadata, the web user agent, MCP client identification and the Windows version resource use `version.py`. The packaged smoke check uses a temporary profile with background probes disabled.
- Profile reads check file identity and size. Writes stop at 32 MiB per JSON file. Ambiguous JSON keys and non-finite numbers are rejected. Search retains fewer tokens, and each embedding batch rechecks the model before sending text.
- Ollama JSON replies and concurrent stream readers have limits. Desktop dispatch rechecks resolved targets and observable protocol handlers after approval. A failed action log blocks further desktop attempts until the profile is usable after restart.
- Manage local facts, preferences and rolling excerpts. Search selected files, add prompt skills and track plan steps across sessions.
- Optionally combine local Ollama embeddings with TF-IDF. Confirm the embedding model download from Memory. Existing chat and keyword search work without it.
- Approve web and MCP calls individually. Discovery asks before starting configured programs. Disabled tools are excluded from dispatch, repeated calls keep their result order, and cancellation stops follow-up requests.
- Try Windows desktop tools in dry run. Live input and experimental visual targeting are restricted to a verified Notepad editor. Each proposed point requires review. Use Stop or hold F8 to interrupt pending work.
- Chat checks Ollama’s installed model metadata before every request, including tool follow-ups. Pulls can still request new models. The app rejects `:cloud` and `-cloud` suffixes and checks local model metadata after a download. Windows setup verifies the Ollama Inc. signature on both the installer and the executable it starts.
- Attachments reject symbolic links and Windows reparse points. Deleting a conversation also removes its source-linked memories and prunes their cached vectors.
- MCP startup approvals show resolved executables and working directories. The app skips servers it cannot resolve and rechecks the reviewed settings before launch. Changing the command or arguments in the form clears the saved environment for that entry. Existing configurations with blocked environment overrides or inline interpreter code need editing. Use a trusted script file. Closing or timing out a server requests process tree cleanup.

## Upgrade and privacy

Keep backups of `~/.localagent-desktop` private. Memory is enabled by default. Hybrid retrieval and model tools are off by default. Clearing memory leaves chat history and file vectors intact.

- Check the size of existing history before upgrading. Oversized, linked or invalid history opens with saving disabled. Close the app, keep a private copy and restore a valid file under the limit before restarting. No automatic history truncation or archive is provided.
- Ollama’s loopback API remains unauthenticated. Model checks rely on the responding service reporting accurate metadata.
- Chats, sent file excerpts, tool history and MCP environment values remain in plaintext. Conversation deletion cannot erase backups. MCP servers run with your user privileges and can access files and the network. Avoid storing secrets in chat or server configuration.
- Browsers handle their own DNS and redirects. Windows controls protocol handlers and shortcut targets, which can change after approval. Review each launch.
- LocalAgent Windows builds remain unsigned. The Ollama signature check applies only to the engine and installer. See [Security policy](SECURITY.md) for limitations.

## Unsigned Windows build (no code-signing certificate)

LocalAgent.exe is a portable, unsigned PyInstaller build. Windows
SmartScreen may show "Windows protected your PC" / unknown publisher on
first run. This is expected for unsigned builds and is not by itself a
malware verdict, but only proceed if you downloaded from the official
GitHub release and the SHA-256 in SHA256SUMS.txt matches
`Get-FileHash .\LocalAgent.exe -Algorithm SHA256`. Do not bypass
SmartScreen for copies from any other source. No administrator rights are
required; uninstalling is closing the app and deleting the EXE (profile
data in ~/.localagent-desktop and Ollama models remain until you delete
them).

## Known issues

- Unsigned build: SmartScreen warning as above; some antivirus tools may
  flag one-file PyInstaller binaries heuristically.
- Visual desktop clicks are experimental and restricted to a verified
  Notepad editor; accuracy on physical Windows is still being validated.
- Embedding retrieval quality depends on the local nomic-embed-text model;
  without it, search falls back to TF-IDF.
- Profile, memory and MCP configuration are stored in plaintext locally.
- Ollama's loopback API is unauthenticated; use a trusted machine/account.
