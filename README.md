# Google GCE TDX firmware, rebuilt from source

Google Compute Engine's Confidential VM firmware (an OVMF/edk2 build, measured into MRTD on TDX and
into the launch measurement on SEV-SNP) ships only as binaries: a modified edk2 with a private
`GooglePkg`, host-delegated Secure Boot and variables, and BoringSSL crypto. The measurement proves
which binary ran, but not what it does, so trusting a GCP Confidential VM means trusting an opaque
root of trust. (AWS EC2's OVMF, by contrast, is reproducible from source with Nix.) This repository
reconstructs one of Google's images, `gce-ovmf-tdx-624ac419.fd`, from readable source, so that what
the measurement covers can be read and audited.

**Status: every module of that image now rebuilds byte-identically, and the whole `OVMF.fd` built here
is the image Google signed:** its SHA-384 (`624ac419...4b280fb1`) has a Google endorsement whose
signature verifies against the pinned Google Confidential Computing root, and CI fails if that ever
stops being true. Read the caveats below before relying on it.

The reproduced image and Google's signature over it, as published by Google:

| | |
|---|---|
| Firmware image | [`624ac419...4b280fb1.fd`](https://storage.googleapis.com/gce_tcb_integrity/ovmf_x64_csm/624ac419f063f0d17a261e6ba512174cd174194ffd06e72531dce3514ec7e148aa876331b95dfa20cd4341004b280fb1.fd) |
| Detached signature (endorsement) | [`624ac419...4b280fb1.fd.signed`](https://storage.googleapis.com/gce_tcb_integrity/ovmf_x64_csm/624ac419f063f0d17a261e6ba512174cd174194ffd06e72531dce3514ec7e148aa876331b95dfa20cd4341004b280fb1.fd.signed) |
| Root certificate | [`GCE-cc-tcb-root_1.crt`](https://pki.goog/cloud_integrity/GCE-cc-tcb-root_1.crt) (pinned in `tools/trust/`, cert SHA-256 `e876bc69...6cb0f18c`) |
| SHA-384 (the object name) | `624ac419f063f0d17a261e6ba512174cd174194ffd06e72531dce3514ec7e148aa876331b95dfa20cd4341004b280fb1` |
| SHA-256 | `d502325913282ecc44e0214f92389a3074fe450d97148caca564fc4b2c50effb` |
| Built (per the endorsement) | 2026-07-31T09:52:02Z, Google CL 957008435, measurements for SEV-SNP and TDX |

To check it yourself without building: download both files, then run
`python3 -I tools/release-verify.py <image.fd> --endorsement <image.fd.signed> --verify-signature
--root-cert tools/trust/GCE-cc-tcb-root_1.crt` (needs the `cryptography` package).

## Caveats

- **This is messy.** The source was steered until the compiler produced Google's exact bytes. It is
  a reconstruction, not Google's source: names are ours, structure is our best reading, and some of it
  exists only to reproduce layout. Every patch, with its evidence and what is ours, is in `notes/PATCHES.md`.
- **Four functions are inline assembly, not C.** Where no faithful C we could find produced the image's
  bytes, the function body is naked inline assembly transcribed from the image, in a sibling
  `*Asm.c` file, with the readable C kept beside it. That is 4 of 23,460 linked functions,
  **11,058 bytes, or 0.24% of the 4.53 MB of compiled code** in the image's 119 modules:

  | Function | Module | Bytes | Entry |
  |---|---|---|---|
  | InstallQemuFwCfgTables | QemuFwCfgAcpiPlatform | 8,455 | G268 |
  | ParseCsvAndAddBootOption | BdsDxe | 1,046 | G267 |
  | FindBootCsvWithinDirectory | BdsDxe | 956 | G267 |
  | ReadFileToNewBuffer | BdsDxe | 601 | G267 |

  (Down from six: the two Secure-Boot crypto functions `IsCertHashFoundInDbx` and
  `PvUefiPkcs7GetSigners` were reduced to byte-identical readable C in G270 (one was a control-flow
  reconstruction fix, the other a stray codegen pin), so the Secure-Boot verification path is now
  fully reviewable as C.) The asm copies build on X64 only; every other architecture builds the C.
  Built from the C, these four functions still differ from the image by a few bytes or instructions
  each (`notes/residuals.md`).
- **Other scaffolding (ours)** reproduces layout rather than Google's code: the static-helper placement
  of PvUefiIsConfidential (G263) and of the 8 helpers after InstallQemuFwCfgTables (G268),
  placeholder declarations that only fix AutoGen line counts (PvUefiLib.inf; BdsDxe.inf, G266),
  PvUefiRuntimeDxe's `.bss` symbol-ordering file (G241), and 15 per-module library-order rules in our
  BaseTools. These are to be unwound into source Google could plausibly have written.
- **One binary is still Google's:** the 128 KiB SeaBIOS CSM (`Csm16.bin`) is copied out of Google's
  image at build time. Its source is not published (see the open request below).
- **One release only.** This matches `624ac419` (built 2026-07-31). Google has published 47 releases
  since 2024-05; the nearest earlier one shares identical code with this one in only 74 of 117
  modules. We do not know what keeping up with new releases would cost.
- **Cost of getting here.** This was essentially a token-burning exercise: most of the work was done by
  AI coding agents running in parallel over many sessions, often by brute-force search over source
  variants. It got to byte-identical, but it was not cheap, and the method does not obviously scale.

## Build

Needs Docker, make, curl and python3. Everything else is pinned and checksum-verified: the clang
snapshot (Chromium LLVM trunk build, 2026-07-17), NASM 3.01, iasl 20250807, and Google's published
image (downloaded from its public bucket at build time, never committed).

    git clone --recurse-submodules https://github.com/lockboot/gce-ovmf-repro
    cd gce-ovmf-repro
    make image-ci      # build environment (`make image` adds the compiler-sweep toolchains)
    make build         # from-source build -> out/<toolchain>/OVMF.fd
    make verify        # fails unless Google's signed endorsement covers our OVMF.fd
    make compare       # per-module comparison against Google's image (diagnostics)

`make verify` (`tools/release-verify.py`) takes the SHA-384 of our `OVMF.fd`, fetches Google's
endorsement for that digest from the public bucket, checks the RSA-PSS signature and the certificate
chain up to `GCE-cc-tcb-root` (pinned in `tools/trust/`, the same certificate Google publishes at
pki.goog), and checks the signed digest equals ours. CI (`.github/workflows/build.yml`) runs
`make build` and `make verify`, so a green run means this commit reproduces the Google-signed image;
it records the digests and the verification result (`measurements.json`) and publishes no firmware
binaries, since the image is byte-for-byte Google's.

The edk2 tree is the submodule `edk2` (github.com/lockboot/edk2, branch `goog-repro`):
edk2-stable202302 (`f80f052277`) plus 503 commits (backports, Google's changes as reconstructed,
layout, crypto), each one a `notes/PATCHES.md` entry. The toolchain is CLANGDWARF DEBUG `-Oz`, no LTO.

## Open request: SeaBIOS source for the CSM blob

Every GCE OVMF image embeds a SeaBIOS binary as the legacy-BIOS CSM (`OvmfPkg/Csm/Csm16/Csm16.bin`,
FFS `1547B4F3-3E8A-4FEF-81C8-328ED647AB1A`, 128 KiB), and it is inside the measured firmware: on TDX
it is part of what MRTD covers. SeaBIOS is LGPLv3, so distributing the binary obliges Google to make
the corresponding source available. As far as we can find, it is not published, and without it this
part of the image cannot be reproduced from source.

- The blob identifies itself as `SeaBIOS (version 1.8.2-google)`: a modified Google build of SeaBIOS
  1.8.2 (2015), with GCE-looking strings such as `Sending Seabios boot VM event.`.
- The version string does not identify the source: the TDX image (`624ac419...`) and the SNP image
  (`3cf4e1fe...`) both say `1.8.2-google` but carry different binaries (~65 KB of 128 KB differ):
  TDX sha256 `624f4e8686b611ac8e87e0183544d368e0ddf8f79ea8eb61f1d72e25ea5ee8ec`,
  SNP sha256 `dbe93dad9d6c916c6870de2054561611d2fffb1882c1441f35147c896f6a6b77`.
- All 47 published images (`gs://gce_tcb_integrity/ovmf_x64_csm/`, 2024-05-06 .. 2026-12-10) carry it.

What to ask for: the exact SeaBIOS source (tree or patches on 1.8.2), build configuration and
toolchain for each Csm16 shipped. Also worth asking why a CSM ships at all in images used for
Confidential VMs, which boot UEFI only; dropping it would remove the blob from the trust base.
Extract it with `python3 -I tools/extract-blobs.py <image.fd> <dir>`.

## Provenance

Images come from Google's public transparency bucket `gs://gce_tcb_integrity/ovmf_x64_csm/` (https,
no auth); the object name is the SHA-384 the firmware is endorsed under. Build time and Google's
internal changelist (CL) come from each image's endorsement, `<name>.fd.signed`
(`python3 -I tools/endorsement.py`); the endorsement's commit field is empty in all 47 images, so the
CL is the only source identifier.

| File | Booted under | Bucket object | Built (endorsement) | Google CL |
|---|---|---|---|---|
| `images/gce-ovmf-tdx-624ac419.fd` (the target) | c3 (Shielded and TDX) | `624ac419...4b280fb1.fd` | 2026-07-31T09:52:02Z | 957008435 |
| `images/gce-ovmf-snp-3cf4e1fe.fd` | n2d SEV-SNP | `3cf4e1fe...b34b3b3.fd` | 2026-10-16T22:14:59Z | 1001116247 |
| `images/svsm/*.igvm` | SNP + SVSM (ephemeral vTPM) | `ovmf_x64_csm/svsm/<meas>.igvm` | | |

The two `.fd` are different releases of one firmware family: the same 117 modules, each image
carrying both the SNP (`AmdSevDxe`, `Tcg2Dxe`) and TDX (`TdxDxe`, `TdTcg2Dxe`) drivers. Google's
binaries (`images/`) and the modules extracted from them (`modules/`) are kept locally and gitignored;
`SHA256SUMS` lists their hashes.
