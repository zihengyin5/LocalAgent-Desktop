# Changelog

## 0.5.0 · unreleased

### Desktop and chat

- Centralized the dark palette, spacing, typography, radii, shadows and timing in `design.py`. Retained Windows DWM materials and added a cached painted backdrop. Explicit painted and solid modes omit motion and composer shadows.
- Added compact switches, keyboard focus indicators, localized empty states, tool names, approval round indicators and per-chat checklist progress. Ctrl+B toggles the sidebar. Copy reply preserves the latest assistant Markdown. A text selection takes precedence.
- Coalesced stream notifications and limited transcript updates to the new tail when earlier messages and labels match. Deferred syntax highlighter and vector cache loading. Reused bounded document token sets and query norms.
- Added local memory, optional embedding recall, folder search, prompt skills, manual plans, approved web and MCP tools and the Windows desktop preview. See the [release draft](RELEASE-NOTES.md) for limits and upgrade guidance.

### Security and build

- Applied strict JSON decoding across storage, Ollama, Qt downloads, vision, tool arguments and MCP. Rejected ambiguous response IDs, unsafe attachment paths and hard-linked attachments. Preserved file provenance through undo.
- Restricted search redirects to provider domains and extended credential filtering. Rechecked desktop mode during approval. Preserved dry run, stop controls, no-shell MCP startup, per-action review, local model checks and Ollama signature checks.
- Removed obsolete v0.1.0 and v0.2.1 publishing jobs and the global unittest error hook. Pinned runtime packages, the Windows builder and CI action revisions. Switched to the smaller Qt Essentials distribution.

### Local verification

Python 3.12 on Linux with PySide6 Essentials 6.12.1, temporary libEGL and Qt offscreen. Unit discovery ran 232 tests with 231 passes and one optional live Ollama skip. An additional 24 UI, glass and composer checks passed at 150% scale. The source smoke test and `pip check` passed. Native Windows acceptance and packaging remain open.

| Synthetic operation | Before, median ms | After, median ms |
| --- | ---: | ---: |
| Append one reply after 400 messages | 65.999 | 1.393 |
| Warm lexical recall over 500 memories | 45.377 | 0.626 |
| Warm scoring of 500 vectors with 768 dimensions | 32.548 | 11.704 |
| Construct and load a populated vector cache | 325.947 | 225.228 |

Run `python benchmark.py` with the Qt runtime available. These local observations use a 1120 × 760 window, one warm-up, nine timed iterations per row and five for cache loading. The cache benchmark forces first access to include deferred parsing. A separate 500-piece burst and redraw took 254.231 ms when feeding the old UI slot directly and 3.055 ms through the new buffered worker with mocked input. Those burst paths have different call overhead. The measurements exclude real model inference, network latency and Windows composition. They provide no guarantee for other machines.

See [remaining work and risks](docs/remaining-and-risks.md).
