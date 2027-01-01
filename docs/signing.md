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
  `SHA256SUMS.txt` **after** signing, from the exact signed bytes, and keep
  the in-app updater verifying the digest of the signed asset.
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

## Recommendation (for maintainer decision, not yet adopted)

1. **Apply to SignPath Foundation first.** The project is MIT-licensed and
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

## Release checklist once a route is chosen

1. Build the EXE from the exact reviewed tree in CI; record commit and
   workflow run.
2. Sign with timestamping (`signtool sign /tr <timestamp-url> /td sha256`
   or the provider's equivalent).
3. Verify: `Get-AuthenticodeSignature .\LocalAgent.exe` shows `Valid` and
   the expected publisher; check on a clean Windows machine what SmartScreen
   actually shows (reputation may still warn at first).
4. Compute `SHA256SUMS.txt` from the signed file; publish EXE + checksums
   together; confirm the in-app updater accepts the signed asset's digest.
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
| OSI-approved licence, no commercial dual-licensing, no proprietary components | MIT (`LICENSE`); bundled dependencies are open source (see `THIRD_PARTY_NOTICES.md`). Ollama and model weights are separate downloads, not bundled. |
| No malware / potentially unwanted programs; no hacking tools | Local Ollama client; desktop actions are opt-in, approval-gated and restricted. The application should describe this plainly, since "desktop automation" can read as dual-use. |
| Actively maintained | Yes — public commit/CI history. |
| Already released in the form to be signed | Yes — portable Windows EXE releases (latest public v0.5.1) built by GitHub Actions. |
| Functionality documented on the download page | README + release notes describe features and limits. |
| Sign only own project/binaries, built verifiably from source | GitHub Actions builds the EXE from this repo; that workflow is the trusted build system to register. |
| MFA for all team members (GitHub and SignPath) | **Maintainer must confirm** GitHub 2FA is on before applying (GitHub required enrolment by 2027-02-14 for this account) and enable MFA on the SignPath account when created. |
| Roles: authors / reviewers / approvers | Single maintainer today: the same person fills all three roles; state that explicitly rather than inventing a team. |
| Code signing policy on the project home page | Draft below — publish it only when the application is actually submitted/approved, since it contains the SignPath attribution line. |
| Artifact metadata enforced (product name/version attributes) | `build.py` writes the Windows version resource; verify product name = project name and product version = `version.py` value on the exact artifact before the first signing request. |
| Manual approval per release; accept OSS technical constraints | Fits the existing tag-gated draft-release flow; add the signing step before checksum computation. |
| Privacy: no data transfer unless user-requested, or a privacy policy | The app is local-first; approved web/MCP/desktop actions are user-initiated. Use the draft sentence below and keep the README "Control and privacy" section as the detailed policy. |
| Uninstall instructions | Already in the README (delete the EXE; profile/Ollama removed separately). |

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
   system registration) and the artifact configuration: single PE file
   `LocalAgent.exe`, product name/version metadata restrictions.
5. Role list (authors/reviewers/approvers — currently the maintainer in
   all three roles).
6. The code signing policy text below, ready to add to the README home
   page and release pages at submission time.

### Steps (maintainer executes; do not automate the application itself)

1. Confirm GitHub 2FA; decide the publisher-name trade-off above.
2. Apply via SignPath's open-source route (about.signpath.io/product/open-source)
   with the materials above; wait for their review — do not announce
   signing before approval.
3. On approval: create the SignPath project, register GitHub Actions as
   the trusted build system, define the artifact configuration and a
   release signing policy bound to the Foundation certificate.
4. Wire CI: submit the unsigned artifact from the tag-gated workflow via
   SignPath's GitHub Action, with the API token in repository secrets
   (never in the repo), manual approval per release, then compute
   `SHA256SUMS.txt` from the signed bytes and verify the updater accepts
   the signed asset's digest.
5. Verify on a clean Windows machine: `Get-AuthenticodeSignature` shows
   `Valid` / "SignPath Foundation", and record what SmartScreen actually
   shows (reputation may still warn at first).
6. Only then publish the code signing policy and update the unsigned
   wording in README/SECURITY/release notes in the same release.

### Draft code signing policy (publish only at submission/approval)

> ## Code signing policy
>
> Free code signing provided by [SignPath.io](https://about.signpath.io),
> certificate by [SignPath Foundation](https://signpath.org).
>
> - Committers and reviewers: the repository maintainer
>   ([@zihengyin5](https://github.com/zihengyin5)).
> - Approvers: the repository maintainer
>   ([@zihengyin5](https://github.com/zihengyin5)).
>
> Privacy: this program will not transfer any information to other
> networked systems unless specifically requested by the user or the
> person installing or operating it. Approved web search/fetch, MCP
> servers and model downloads are user-initiated; see "Control and
> privacy" in the README for details.

### Unsigned-build disclosure copy (current, until a signed build ships)

Use verbatim in release notes; the three READMEs already carry the
equivalent wording in their install sections.

- EN: "This Windows build is **unsigned** (no code-signing certificate), so
  SmartScreen will warn about an unknown publisher. Only proceed if you
  downloaded from the official GitHub release and the SHA-256 in
  `SHA256SUMS.txt` matches `Get-FileHash .\LocalAgent.exe -Algorithm SHA256`.
  Do not bypass SmartScreen for copies from any other source."
- 简体中文："本 Windows 版本**未签名**（无代码签名证书），SmartScreen 会提示
  未知发布者。只有在确从官方 GitHub 发布页下载、且 `SHA256SUMS.txt` 中的
  SHA-256 与 `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` 一致时才应继续；
  不要为其他来源的副本绕过 SmartScreen。"
- 日本語：「この Windows 版は**未署名**（コード署名証明書なし）のため、
  SmartScreen が不明な発行者と警告します。公式 GitHub リリースから入手し、
  `SHA256SUMS.txt` の SHA-256 が
  `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` と一致する場合に限って
  進めてください。他の入手先のコピーでは SmartScreen を回避しないでください。」
