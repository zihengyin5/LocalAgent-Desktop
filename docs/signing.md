# Windows code signing — evaluation

**Current state: LocalAgent Desktop builds are unsigned.** SmartScreen warns
about an unknown publisher, and the only integrity check offered today is the
SHA-256 checksum published with each release. This document evaluates routes
to change that. It is a decision aid, not a claim: no certificate has been
purchased, no application submitted, and no build signed. Prices and
eligibility below were checked on 2027-01-01 against Microsoft documentation
and vendor pages; re-check before spending anything.

## What signing does and does not buy

- Shows a verified publisher name instead of "unknown publisher", and lets
  Windows attribute reputation to that identity across releases.
- Does **not** instantly remove SmartScreen warnings. Since 2024, EV
  certificates no longer bypass SmartScreen; OV, EV and Azure signing all
  build reputation over downloads/time, so early signed releases may still
  warn. Paying an EV premium solely to skip the warning is not justified.
- Does not make the code safe, and does not replace checksums: compute
  `SHA256SUMS.txt` **after** signing, from the exact signed bytes. The
  checksum is the second check, never the publisher authentication.
- Signing must use an RFC 3161 timestamp so signatures stay valid after the
  certificate expires (Azure certificates are short-lived; OV/EV keys must
  live on a hardware token or in a cloud HSM since June 2023 — there is no
  plain `.pfx` file to keep in the repo, and none must ever be committed).

## Routes compared

| Route | Cost (checked 2027-01-01) | Eligibility | Publisher shown | CI fit | Notes |
| --- | --- | --- | --- | --- | --- |
| SignPath Foundation (free for open source) | Free | OSI-licensed project (this repo is MIT), actively maintained, already released in the form to be signed; application and review required | "SignPath Foundation", not the maintainer | Good: builds come from GitHub Actions through their connector, manual approval per release | Cheapest credible route. Trade-off is the publisher name and depending on their review/approval flow. |
| Azure Artifact Signing (formerly Trusted Signing) | ~US$9.99/month Basic (5,000 signatures) + paid Azure subscription | Organisations in listed regions; **individuals only in the USA and Canada** per Microsoft | Your validated identity | Good: cloud signing, OIDC from Actions, no token | The maintainer is an individual outside the USA/Canada, so this is **likely unavailable** unless eligibility expands or an organisation is formed. Verify current regions before planning around it. |
| OV certificate from a CA (e.g. Certum, SSL.com, Sectigo, DigiCert) | Roughly US$129–715/year depending on CA, plus cloud-HSM/token cost if not bundled | Individuals and organisations worldwide, identity validation required | Your validated name | Needs the CA's cloud signing API for CI; a USB token does not fit hosted runners | The route that works today for an individual in Japan who wants their own name on the signature. Compare total cost including key storage, not the headline price. |
| EV certificate | Roughly US$349+/year plus key storage | Stricter organisation validation | Your validated name | Same HSM constraints as OV | Not recommended for this project: since 2024 it buys no SmartScreen advantage over OV. |
| Microsoft Store (MSIX) | Free signing by Microsoft; developer account required | Store policies and review; MSIX packaging | Store listing identity | Store submission pipeline, not the current EXE flow | Signing is free but it changes distribution (Store installs, MSIX sandboxing, review latency) and the portable-EXE/updater model. A later channel, not a drop-in fix. |
| Self-signed certificate | Free | Anyone | Untrusted | Trivial | Development only. SmartScreen/Defender still warn; never present it as publisher verification. |

## Recommendation

**Maintainer decision (2027-01-02): do not apply to SignPath for now.**
Releases stay unsigned with published SHA-256 checksums; the in-app
updater only notifies and links to the official Release page. The
options below are kept for a future revisit.

1. **SignPath Foundation (deferred).** The project is MIT-licensed and
   already releases a Windows EXE built by GitHub Actions, which matches
   their model. Cost is zero; the price is the foundation's name as
   publisher and a manual approval step per release.
2. **If own-name publisher matters** (branding, future paid offerings), buy
   an OV certificate with cloud signing included, and wire it into CI via
   OIDC/short-lived credentials — never a long-lived secret or committed key.
3. **Skip EV** unless a customer or platform explicitly requires it.
4. **Revisit Azure Artifact Signing** only if individual eligibility expands
   beyond the USA/Canada, and **Microsoft Store** only as an additional
   channel with its own packaging work.

Until one route is adopted and a signed build is published and verified on a
clean machine, all user-facing docs must keep saying the build is unsigned.

## Restoring in-app download/install (currently disabled)

The in-app updater is notify-only while builds are unsigned: it shows
release notes and opens the official release page, and never downloads
or installs anything, because a SHA-256 digest served by the same
channel as the file cannot authenticate the publisher. In-app
download/install may be restored only when **all** of these hold:

1. A signed build is published through the chosen route, and the
   updater verifies the downloaded file's Authenticode signature
   **and expected publisher identity** (not merely "a valid signature
   from someone") before replacing or launching anything, failing
   closed on a missing, invalid, expired-without-timestamp or
   wrong-publisher signature.
2. The SHA-256 check against the release digest stays, as the second
   check after publisher verification — it catches a corrupted or
   mismatched asset, it does not replace Authenticode.
3. The verification is exercised on a clean Windows machine (valid
   signature accepted; tampered file and wrong-publisher file
   refused) and covered by regression tests with synthetic fixtures.
4. README/SECURITY wording is updated in the same release that
   restores it — not before.

Until then, any reintroduction of `download`/`install_and_restart`
paths in `updater.py` is a regression, however well the digest check
is implemented.

## Release checklist once a route is chosen

1. Build the EXE from the exact reviewed tree in CI; record commit and
   workflow run.
2. Sign with timestamping (`signtool sign /tr <timestamp-url> /td sha256`
   or the provider's equivalent).
3. Verify: `Get-AuthenticodeSignature .\LocalAgent.exe` shows `Valid` and
   the expected publisher; check on a clean Windows machine what SmartScreen
   actually shows (reputation may still warn at first).
4. Compute `SHA256SUMS.txt` from the signed file; publish EXE + checksums
   together. The updater stays notify-only until the restore conditions
   above are met; a matching digest alone does not re-enable install.
5. Update README/SECURITY wording in the same release — not before.

## SignPath Foundation application pack (prepared, not submitted)

Status: **nothing has been applied for, purchased or signed.** This section
collects what an application needs so the maintainer can decide and submit
in one sitting. Eligibility conditions below are from the SignPath
Foundation terms (signpath.org/terms.html, checked 2027-01-02); re-check
them at submission time, because acceptance is discretionary and includes a
project-reputation review.

### Eligibility vs. this repository

| Condition | This project |
| --- | --- |
| OSI-approved licence, no commercial dual-licensing, no proprietary components | MIT (`LICENSE`). **待确认 / to confirm:** the exact component inventory of the PyInstaller onedir ZIP artifact (see below) — `THIRD_PARTY_NOTICES.md` covers declared dependencies, but every bundled DLL/module in the shipped ZIP must be listed and licence-checked before applying. Ollama and model weights are separate downloads, not bundled. |
| No malware / potentially unwanted programs; no hacking tools | Local Ollama client; desktop actions are opt-in, approval-gated and restricted. The application should describe this plainly, since "desktop automation" can read as dual-use. |
| Actively maintained | Yes — public commit/CI history. |
| Already released in the form to be signed | Yes — portable Windows releases (latest public v0.5.1) built by GitHub Actions. |
| Functionality documented on the download page | README + release notes describe features and limits. |
| Sign only own project/binaries, built verifiably from source | GitHub Actions builds the EXE from this repo; that workflow is the trusted build system to register. |
| MFA for all team members (GitHub and SignPath) | **Maintainer must confirm** GitHub 2FA is on before applying (GitHub required enrolment by 2027-02-14 for this account) and enable MFA on the SignPath account when created. |
| Roles: Authors / Reviewers / Approvers | Three distinct roles (see definitions below). Single maintainer today: the same person fills all three; state that explicitly in the application and the published policy rather than inventing a team or implying separation of duties that does not exist. |
| Code signing policy on the project home page | Draft below. **Timing correction:** the policy must be published on the project home page **before/at application submission**, because the review checks it — waiting until after approval (as an earlier draft of this document said) would fail that check. The maintainer decision point is therefore *before* submitting: publishing the policy is part of applying. Until a signed build actually ships, the unsigned-build disclosure stays next to it, and the policy must not claim signing is already in effect. |
| Artifact metadata enforced (product name/version attributes) | `build.py` writes the Windows version resource; verify product name = project name and product version = `version.py` value on the exact artifact before the first signing request. |
| Manual approval per release; accept OSS technical constraints | Fits the existing tag-gated draft-release flow; add the signing step before checksum computation. |
| Privacy: no data transfer unless user-requested, or a privacy policy | Itemised per channel below (GitHub update check, Ollama, search/fetch, MCP). One channel is **not** purely user-initiated — the automatic update check — so the blanket "unless specifically requested" sentence is not sufficient on its own; publish the itemised version. |
| Uninstall instructions | Already in the README (delete the unzipped folder; profile/Ollama removed separately). |

### Roles: Authors / Reviewers / Approvers (three separate lists)

SignPath's model separates who may write code, who reviews it, and who
may approve a signing request. The published policy and the application
must list all three separately, even when one person fills them all:

- **Authors** — write and commit code to the repository.
- **Reviewers** — review changes before they are merged/released.
- **Approvers** — approve each signing request / release for signing.

Current state, to state verbatim: the maintainer
([@zihengyin5](https://github.com/zihengyin5)) is the sole Author,
Reviewer and Approver. There is no separation of duties today; if
contributors are added, assign the three lists deliberately (an
Approver who is not the Author of the change is the point of the
split) and update the policy page in the same change. MFA applies to
every person on any of the three lists.

### Privacy, itemised by channel

The policy page must describe each network channel, not one blanket
sentence:

- **GitHub update check** — automatic shortly after launch (at most
  twice a day, a version can be skipped) plus a manual button.
  Contacts `api.github.com` (fallback `github.com`); sends no
  credentials or profile data; GitHub sees the IP address and a
  User-Agent with the app version. Notify-only: nothing is downloaded
  or installed by the app.
- **Ollama** — chat/embeddings/vision go to the user's local Ollama at
  `127.0.0.1:11434`. Model downloads are user-initiated and performed
  by Ollama from its registry; the optional first-run setup downloads
  the Ollama installer from Ollama's official source after user
  confirmation and signature verification.
- **Web search/fetch** — only after per-call approval: the approved
  query goes to DuckDuckGo/Bing, or the approved URL is fetched from
  its public HTTPS host. Results are untrusted input.
- **MCP servers** — user-configured local programs run with the user's
  privileges; they receive their configured arguments/environment in
  cleartext at launch and may use the network independently. The app
  does not send profile data to them beyond approved tool-call
  arguments.

### Onedir component inventory — 待确认 (confirm before applying)

The signed file is `LocalAgent.exe` inside a PyInstaller onedir ZIP, so "no proprietary
components" covers everything packed inside it, not just
`requirements.txt`. Before applying, produce and check this list from
the exact artifact to be signed (PyInstaller archive/TOC listing of
the built EXE, not from memory):

- [ ] CPython runtime and standard-library modules (PSF licence).
- [ ] PySide6 / Qt libraries and plugins actually bundled (LGPLv3 /
      GPLv3 — confirm which, and that LGPL relinking/source
      obligations are met by the onedir form: Qt libraries stay replaceable files under `_internal/`, with LGPL/GPL texts in `licenses/`).
- [ ] shiboken6 and its embedded signature-support modules.
- [ ] `requests` and its dependency chain (urllib3, certifi — note
      the bundled CA bundle — charset-normalizer/idna).
- [ ] OpenSSL DLLs bundled via Python/Qt, and any other native DLLs
      (list each file name + origin + licence).
- [ ] Microsoft Visual C++ runtime DLLs, if bundled (redistributable
      terms — confirm they do not count as a proprietary component
      problem, or exclude/rely on the system runtime).
- [ ] Fonts, icons and other assets packed into the bundle, with origin.
- [ ] Reconcile the result against `THIRD_PARTY_NOTICES.md`; update
      the notices file in the same change if anything is missing.

Status: **not yet done**. Do not assert "all bundled components are
open source" in the application until this inventory exists.

Open risks to state honestly in the application: the project is young with
a small user base (reputation review is the main discretionary hurdle), and
the publisher shown to users will be "SignPath Foundation", not the
maintainer.

### Materials to have ready

1. Repository URL, licence (MIT), one-paragraph project description, and
   the download/release page URL showing the released EXE form.
2. Maintainer identity/contact for the SignPath account, with MFA ready.
3. Confirmation that GitHub 2FA is enabled for every committer.
4. The GitHub Actions workflow that builds the artifact (trusted build
   system registration) and the artifact configuration: `LocalAgent.exe` inside the onedir ZIP, product name/version metadata restrictions.
5. Three separate role lists (Authors / Reviewers / Approvers —
   currently the maintainer in all three, stated as such).
6. The code signing policy text below, **published on the README home
   page before submitting** (the review checks it there), with the
   unsigned-build disclosure kept alongside until a signed build ships.
7. The completed onedir component inventory (above), reconciled with
   `THIRD_PARTY_NOTICES.md`.

### Steps (maintainer executes; do not automate the application itself)

1. Confirm GitHub 2FA; decide the publisher-name trade-off above;
   finish the onedir component inventory.
2. Publish the code signing policy on the project home page (roles,
   itemised privacy, attribution), keeping the unsigned disclosure.
   This is part of applying, not a post-approval step.
3. Apply via SignPath's open-source route (about.signpath.io/product/open-source)
   with the materials above; wait for their review — do not announce
   signing as in effect before approval and a published signed build.
4. On approval: create the SignPath project, register GitHub Actions as
   the trusted build system, define the artifact configuration and a
   release signing policy bound to the Foundation certificate.
5. Wire CI (checklist below).
6. Verify on a clean Windows machine: `Get-AuthenticodeSignature` shows
   `Valid` / "SignPath Foundation", and record what SmartScreen actually
   shows (reputation may still warn at first).
7. Update the unsigned wording in README/SECURITY/release notes in the
   same release as the first signed build — the policy page is already
   up (step 2); only the "unsigned" claims change now.

### CI wiring checklist (details to settle at implementation time)

- [ ] Trusted build system registration: repository, workflow file and
      the exact job that produces the unsigned artifact; origin
      restrictions so only the tag-gated release workflow (not PRs,
      branches or manual dispatch from forks) can request signing.
- [ ] Artifact configuration: `LocalAgent.exe` inside the onedir ZIP, product
      name/version metadata restrictions matching `build.py`'s version
      resource and `version.py`; reject artifacts that do not match.
- [ ] Signing policy: Foundation certificate, manual approval by an
      Approver per release, no auto-approval; who is notified and how
      a request is cancelled.
- [ ] Credentials: SignPath API token in repository secrets only,
      scoped to this project, with a rotation/revocation note; never
      in the repo, logs or artifacts. OIDC/short-lived credentials
      preferred where the connector supports them.
- [ ] Workflow change route: the GitHub App used to push this
      repository lacks workflow permission (see CONTRIBUTING), so
      confirm how `.github/workflows/` changes reach upstream before
      planning the wiring around them. Pin the SignPath action by
      commit SHA like every other action; keep `permissions:` read-only
      except the publish job.
- [ ] Pipeline order: build unsigned EXE in CI → submit for signing →
      manual approval → download signed artifact → verify
      Authenticode status/publisher + RFC 3161 timestamp → compute
      `SHA256SUMS.txt` from the signed bytes → draft release with
      ZIP + checksums. A signing failure must fail the release, never
      fall back to publishing the unsigned artifact as if signed.
- [ ] Provenance record per release: commit, workflow run, SignPath
      signing request/approval, signed-file SHA-256; keep with the
      release notes.
- [ ] Updater stays notify-only in the first signed release; restoring
      in-app install is the separate gate above.

### Draft code signing policy (publish on the home page before submitting the application)

> ## Code signing policy
>
> Free code signing provided by [SignPath.io](https://about.signpath.io),
> certificate by [SignPath Foundation](https://signpath.org).
>
> - Authors: the repository maintainer
>   ([@zihengyin5](https://github.com/zihengyin5)).
> - Reviewers: the repository maintainer
>   ([@zihengyin5](https://github.com/zihengyin5)).
> - Approvers: the repository maintainer
>   ([@zihengyin5](https://github.com/zihengyin5)).
>
> The same person currently fills all three roles; there is no
> separation of duties today.
>
> Privacy: this program is local-first. It contacts GitHub for an
> update check shortly after launch (at most twice a day; no
> credentials or profile data sent, notify-only — it never downloads
> or installs updates itself). Chat goes to the user's local Ollama;
> model downloads are user-initiated. Web search/fetch happens only
> after per-call approval. User-configured MCP servers run locally
> with the user's privileges and may use the network independently.
> See "Control and privacy" in the README for the itemised details.

### Unsigned-build disclosure copy (current, until a signed build ships)

Use verbatim in release notes; the three READMEs already carry the
equivalent wording in their install sections.

- EN: "This Windows build is **unsigned** (no code-signing certificate), so
  SmartScreen will warn about an unknown publisher. Only proceed if you
  downloaded from the official GitHub release and the SHA-256 in
  `SHA256SUMS.txt` matches `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256`.
  Do not bypass SmartScreen for copies from any other source."
- 简体中文："本 Windows 版本**未签名**（无代码签名证书），SmartScreen 会提示
  未知发布者。只有在确从官方 GitHub 发布页下载、且 `SHA256SUMS.txt` 中的
  SHA-256 与 `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256` 一致时才应继续；
  不要为其他来源的副本绕过 SmartScreen。"
- 日本語：「この Windows 版は**未署名**（コード署名証明書なし）のため、
  SmartScreen が不明な発行者と警告します。公式 GitHub リリースから入手し、
  `SHA256SUMS.txt` の SHA-256 が
  `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256` と一致する場合に限って
  進めてください。他の入手先のコピーでは SmartScreen を回避しないでください。」
