# Release procedure (DRAFT, lane6)

For lane1/the user to review and place at the repo root (e.g. RELEASE.md on lockboot/gce-ovmf-repro).
How a reproduction is measured, verified against Google's signed endorsement, attested and published.
Written for: a maintainer cutting a release of the reproduction.

## What a release is (and is not)
A release packages a **from-source** build of GCE's OVMF together with proof of how it compares to
Google's endorsed image. A release is NOT a redistribution of Google's firmware: Google's exact-hash
baseline image (`OVMF-baseline.fd`, which carries Google's bytes for the not-yet-reproduced modules)
is never published. Two kinds of release:

- **Full reproduction** -- the from-source `OVMF.fd` hashes identically to Google's image. Its
  SHA-384 then equals the digest Google's endorsement is signed over, so Google's own signature
  covers our from-source bytes. This is the goal.
- **Partial reproduction** -- the from-source `OVMF.fd` does not yet hash-match (some modules remain
  in the substitution ledger). It is published only for inspection, clearly labelled, as a
  GitHub *pre-release*, accompanied by the `fddiff` report of what still differs. It is never offered
  as a substitute for Google's image.

## Trust chain (what the release proves)
1. **Reproducible build.** `SOURCE_DATE_EPOCH`, the pinned LLVM-trunk toolchain snapshot, and the
   fixed Blaze workspace path are all in the `Makefile`, so the build is deterministic and the
   embedded paths match Google's.
2. **Exact FD assembly.** `make baseline` rebuilds the `.fd` substituting Google's sections for the
   modules not yet reproduced and checks the SHA-256 (`tools/hashcheck.py`). This proves FV assembly,
   compression and padding are byte-exact; only module content remains (`baseline-blobs.txt`).
3. **Measurement vs endorsement.** `tools/release-verify.py` computes the from-source `.fd`'s SHA-256
   (artifact id) and SHA-384 (the measurement Google endorses under -- the bucket object is named by
   this digest), fetches `<sha384>.fd.signed` from Google's public transparency bucket, decodes it
   (`tools/endorsement.py`) and checks that the digest Google signed (VMGoldenMeasurement field 5)
   equals ours. A match means Google's signature covers exactly the bytes we built.
   - For a full reproduction the fetch succeeds and matches -> `reproduced: true`.
   - For a partial reproduction no endorsement exists for our digest (HTTP 404) -> `reproduced:
     false`; the release is a pre-release.
4. **Provenance.** `actions/attest-build-provenance` (GitHub OIDC, keyless -- we hold no signing key)
   attests that this workflow built the published `OVMF.fd` from this commit (SLSA provenance).
5. **Declared inputs.** `Csm16` (SeaBIOS 1.8.2-google) has no source yet; it is a declared binary
   input, listed with its SHA-256 and provenance in `declared-inputs.txt`, never presented as built.

## How to cut a release
1. Pick the commit (a green `build` CI run on it; `make -s compare` with no IDENTICAL/REBASED loss).
2. Tag it `repro-v<YYYY.MM.DD>` matching the target image's endorsement build date, and push the tag.
   (Or run the `release` workflow by hand via *workflow_dispatch* with the ref.)
3. The `release` workflow builds, verifies, and attests, then **waits** on the `release`
   environment. This environment MUST be configured once in repo Settings -> Environments with the
   user as a *required reviewer*: approving the deployment is the per-release "go". Nothing is
   published before that approval.
4. On approval it creates the GitHub Release (a pre-release unless `reproduced: true`) with:
   `OVMF.fd`, `measurements.json`, `fddiff.txt`, `declared-inputs.txt`, `baseline-blobs.txt`, and the
   provenance attestation.

## Verifying a published release (consumer side)
- `sha256sum OVMF.fd` == `measurements.json.sha256`.
- `gh attestation verify OVMF.fd --repo lockboot/gce-ovmf-repro` -> provenance from this workflow.
- For a full reproduction: `sha384sum OVMF.fd` == `measurements.json.sha384` ==
  `measurements.json.endorsement.sha384`, and that digest names a real object in
  `gs://gce_tcb_integrity/ovmf_x64_csm/` -> Google endorsed these exact bytes.

## Open item for the user (not decided here)
The published from-source `OVMF.fd` embeds the `Csm16` SeaBIOS blob (built with `GCE_BLOBS=TRUE`; a
bootable CSM image needs it). SeaBIOS is LGPL, and the blob is Google's. Whether the project
redistributes that blob inside the released `.fd`, ships a Csm16-excluded variant, or waits on the
SeaBIOS source request (README "Open request") is a licensing/policy decision for the user. The
draft labels and hashes it as a declared input but does not resolve redistribution.
```
Local parity (optional): `make release-verify` runs tools/release-verify.py on out/*/OVMF.fd
against the fetched endorsement; see the Makefile draft snippet in release-makefile.draft.
```
