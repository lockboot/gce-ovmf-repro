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

A release is one-per-blob: it corresponds to a single chosen upstream Google TDX blob (the pinned
`images/gce-ovmf-tdx-624ac419.fd`), and its endorsement is the detached `<sha384>.fd.signed` for that
blob. Releasing another blob means adding its `SHA256SUMS` + `OBJ_` entry and tagging for it.

## Trust chain (what the release proves)
1. **Reproducible build.** `SOURCE_DATE_EPOCH`, the pinned LLVM-trunk toolchain snapshot, and the
   fixed Blaze workspace path are all in the `Makefile`, so the build is deterministic and the
   embedded paths match Google's. `make build`/`make baseline` first runs the `patches` target, which
   applies the carried GCE source patches (`patches/boringssl/*.patch`, notes/PATCHES.md B100) to the
   pinned submodule's working tree; `.gitmodules` marks that submodule `ignore=dirty` so the applied
   patch keeps the tree clean. The exact-hash build therefore includes those patches by construction.
2. **Exact FD assembly.** `make baseline` rebuilds the `.fd` substituting Google's sections for the
   modules not yet reproduced and checks the SHA-256 (`tools/hashcheck.py`). This proves FV assembly,
   compression and padding are byte-exact; only module content remains (`baseline-blobs.txt`).
3. **Measurement vs endorsement (digest binding).** `tools/release-verify.py` computes the
   from-source `.fd`'s SHA-256 (artifact id) and SHA-384 (the measurement Google endorses under --
   the bucket object is named by this digest), fetches `<sha384>.fd.signed` from Google's public
   transparency bucket, decodes it (`tools/endorsement.py`) and checks that the digest Google signed
   (VMGoldenMeasurement field 5) equals ours. A match means Google's endorsement is over exactly the
   bytes we built.
   - For a full reproduction the fetch succeeds and matches -> `reproduced: true`.
   - For a partial reproduction no endorsement exists for our digest (HTTP 404) -> `reproduced:
     false`; the release is a pre-release.
4. **Signature verification (final gate).** With `--verify-signature`, `release-verify.py` performs
   the full cryptographic check Google documents ("Verify a Confidential VM instance's firmware"):
   - the signer certificate (`CN=GCE-uefi-signer, O=Google`) chains to Google's Confidential
     Computing TCB root (`CN=GCE-cc-tcb-root`);
   - the root is **pinned**: its cert SHA-256 must equal `ROOT_CERT_SHA256` baked into the tool
     (`e876bc69...b0f18c`), which is the root Google publishes at
     `https://pki.goog/cloud_integrity/GCE-cc-tcb-root_1.crt` (committed at
     `tools/trust/GCE-cc-tcb-root_1.crt`; confirmed byte-identical to the one embedded in the
     endorsement). This is the out-of-band trust anchor: a forged endorsement carrying its own root
     is rejected, so verification is not circular;
   - the root self-signature and the signer-cert signature (both RSA-PSS) verify;
   - the endorsement signature (RSA-4096 PSS / SHA-256) verifies over the golden-measurement bytes
     with the signer's key, and the signer cert's validity window covers the endorsement build time.
   On any failure (bad signature, tampered blob, non-pinned root) the tool exits non-zero and the
   release job fails. A green signature gate means **Google's own TCB signature verifies over the
   bytes we built from source** -- the final public proof.
5. **Provenance.** `actions/attest-build-provenance` (GitHub OIDC, keyless -- we hold no signing key)
   attests that this workflow built the published `OVMF.fd` from this commit (SLSA provenance).
6. **Declared inputs.** `Csm16` (SeaBIOS 1.8.2-google) has no source yet; it is a declared binary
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
- Independent signature check (no trust in this repo's tooling needed): run Google's own verifier,
  `gcetcbendorsement verify --root_cert <pki.goog root> <sha384>.fd.signed`, or re-run
  `tools/release-verify.py OVMF.fd --fetch --verify-signature --root-cert
  tools/trust/GCE-cc-tcb-root_1.crt`. Both confirm Google's TCB signature verifies over the
  published bytes, anchored to the pki.goog root.

## Csm16 (decided, user 2026-12-25)
The published from-source `OVMF.fd` embeds the `Csm16` SeaBIOS blob (built with `GCE_BLOBS=TRUE`; a
bootable CSM image needs it). DECISION: Csm16 is pulled in from the image as a declared input --
listed with its SHA-256 and provenance (SeaBIOS 1.8.2-google, from the image) in
`declared-inputs.txt` -- until Google provides the SeaBIOS source (README "Open request"). There is
NO Csm16-excluded variant. It is never presented as built from source.
```
Local parity (optional): `make release-verify` runs tools/release-verify.py on out/*/OVMF.fd
against the fetched endorsement; see the Makefile draft snippet in release-makefile.draft.
```
