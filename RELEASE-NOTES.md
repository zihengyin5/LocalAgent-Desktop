# LocalAgent Desktop · next release draft

Unpublished development build. Windows acceptance is pending.

## Changes

- Manage local facts, preferences and rolling excerpts. Search selected files, add prompt skills and track plan steps across sessions.
- Optionally combine local Ollama embeddings with TF-IDF. Confirm the embedding model download from Memory. Existing chat and keyword search work without it.
- Approve web and MCP calls individually. Discovery asks before starting configured programs. Disabled tools are excluded from dispatch, repeated calls keep their result order, and cancellation stops follow-up requests.
- Try Windows desktop tools in dry run. Live input and experimental visual targeting are restricted to a verified Notepad editor. Each proposed point requires review. Use Stop or hold F8 to interrupt pending work.

## Upgrade and privacy

Back up the plaintext profile under ~/.localagent-desktop before upgrading. Memory is enabled by default. Hybrid retrieval and model tools are off by default. Clearing memory leaves chat history and file vectors intact. Review selected files, outgoing arguments and clipboard disclosures. MCP programs run with user privileges. Do not put secrets into chat or server arguments.

## Release checks still open

- Run the full Qt suite and packaged smoke test on a physical Windows PC. Launch Bilibili, YouTube and Notepad, exercise fallback handlers, focus the exact window, insert text and save manually. Test clipboard denial, changed titles, F8 during a task, high DPI and unsupported captures.
- With local llama3.2-vision, confirm that rejecting capture or the highlighted preview produces no click. Verify the actual editor click and the changed-screen veto.
- Pull nomic-embed-text with confirmation. Compare 20 fixed paraphrase queries, restart with a populated cache, go offline, edit and delete entries. Verify download cancellation and the selected chat model.
- Check live web search, real stdio MCP servers and model tool compatibility. No Windows, live provider or retrieval quality claim follows from the simulated tests.
