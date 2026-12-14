# Security policy

Security fixes currently target the latest release and main. Include the affected tag or commit when reporting an issue.

## Private reports

Use GitHub’s **Report a vulnerability** option under Security if available. If unavailable, open a public issue asking the maintainer for a private reporting channel. Keep technical details private until a channel is confirmed. Include a minimal reproduction using synthetic data, operating system, Ollama version, impact and any suggested fix. Never include access tokens, personal files or raw chat history.

## Trust boundaries

- The app expects a trusted Ollama service at 127.0.0.1 port 11434. There is no authentication of other local processes. Avoid shared, untrusted accounts. Use local models for private conversations. Cloud-backed models may transmit conversation contents.
- Chats and sent file excerpts are stored in plaintext in ~/.localagent-desktop/chat.json. Keep backups private. Removing a chat does not erase copies in backups.
- Treat model output as untrusted. HTML and automatic resource loading are disabled. Calculator calls need approval. Inspect selected text before sending. Only the setup button opens the official download page after confirmation.
- Windows builds are unsigned. Verify downloads against the checksum from the official release. PR artifacts are for testing only.
