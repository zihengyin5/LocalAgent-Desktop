# Security policy

Security fixes currently target the latest release and main. Include the affected tag or commit when reporting an issue.

## Private reports

Use GitHub’s **Report a vulnerability** option under Security if available. If unavailable, open a public issue asking the maintainer for a private reporting channel. Keep technical details private until a channel is confirmed. Include a minimal reproduction using synthetic data, operating system, Ollama version, impact and any suggested fix. Never include access tokens, personal files or raw chat history.

## Trust boundaries

- The app expects a trusted Ollama service at 127.0.0.1 port 11434. There is no authentication of other local processes. Avoid shared, untrusted accounts. Use local models for private conversations. Cloud-backed models may transmit conversation contents.
- Chats and sent file excerpts are stored in plaintext in ~/.localagent-desktop/chat.json. Keep backups private. Removing a chat does not erase copies in backups.
- Treat model output as untrusted. HTML and automatic resource loading are disabled. Memory, imported files, websites and tools can carry hostile instructions. Review every call, including its arguments and recipient. Never approve sharing credentials. Filters cannot recognize every secret.
- Web fetch validates and pins public HTTPS destinations. URLs opened in a separate browser follow its DNS, redirect and authentication rules. Desktop input is limited to a Notepad editor. Confirm the target and use F8 on Windows to stop pending work.
- MCP testing and discovery launch native programs with user privileges. Only configure trusted executables, arguments and environments. They can read files, run commands, start other processes or send data independently of the client. Server configuration, memory, vectors and tool history are local plaintext. Avoid storing credentials in arguments or configuration.
- Windows builds are unsigned. Verify downloads against the checksum from the official release. PR artifacts are for testing only.
