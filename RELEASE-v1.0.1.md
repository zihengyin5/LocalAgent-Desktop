# LocalAgent Desktop v1.0.1

In-app updates are here: no more manual download, unzip and replace.

## What's new

- **Download and install from inside the app.** When a newer release
  exists, **Check for updates** offers **Download and install**: the
  app downloads `LocalAgent-Windows-x64.zip` from this repository's
  official release with a progress percentage, verifies the SHA-256
  digest GitHub publishes for the asset, extracts it safely beside
  your install, and -- after you confirm the restart -- closes,
  swaps the whole app folder and reopens. The old version is kept
  as a timestamped backup folder next to the app, and a failed swap
  rolls back automatically. Your profile data is untouched.
- Everything from v1.0.0 (local Ollama agent workbench: memory,
  knowledge base, task engine, permission center, MCP, desktop
  tools off by default) is unchanged.

## Install (first time)

1. Download `LocalAgent-Windows-x64.zip` below.
2. Unzip it and run `LocalAgent\LocalAgent.exe`. Keep the whole
   `LocalAgent` folder together (Qt libraries live in `_internal\`).
3. Future versions update from inside the app.

## Honest limits

- Builds are **unsigned**: Windows SmartScreen may warn on first run
  (More info -> Run anyway). The in-app updater's SHA-256 check
  proves the download is intact, not who published it, so installing
  always asks for your confirmation first.
- Automatic install needs a writable folder beside the app; source
  copies and protected locations fall back to the release page.
