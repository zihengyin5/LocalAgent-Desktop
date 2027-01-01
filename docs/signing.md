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
