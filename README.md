# Google GCE virtual UEFI firmware: analysis artifacts

Other notes:

 * https://ethresear.ch/t/physical-integrity-attestation-and-the-state-of-permissionless-tees/24964/4

## Goal

Reproduce GCE's TDX firmware (the OVMF image measured into MRTD for GCP TDX instances) entirely
from readable source, as public-goods work. The measurement proves which binary ran, but Google
ships only binaries of a modified edk2 (patched modules, a private `GooglePkg`, host-delegated Secure
Boot and variables, BoringSSL crypto), so trusting GCP TDX currently means trusting an opaque
root of trust. AWS EC2's OVMF, by contrast, is reproducible from source (Nix). Success = every module
rebuilt from source that is published and readable, byte-identical to the image Google endorses.
Binaries extracted from the published image are an acceptable interim stand-in for parts not yet
reconstructed (so the full image can be assembled and checked), but each one is a gap to close, not
an end state. Progress and evidence: `PATCHES.md`.

## Build

Needs Docker, make, curl and python3. Everything else is pinned and checksum-verified: the clang
snapshot (Chromium LLVM trunk build), NASM, iasl, and Google's published image (downloaded from its
public bucket at build time, never committed).

    git clone --recurse-submodules https://github.com/lockboot/gce-ovmf-repro
    cd gce-ovmf-repro
    make image-ci      # build environment (`make image` adds the compiler-sweep toolchains)
    make baseline      # from-source build -> out/<toolchain>/OVMF.fd, then the exact-hash check
    make compare       # per-module comparison against Google's image

CI (`.github/workflows/build.yml`) runs the same steps and publishes the from-source `OVMF.fd`
and the reports. Our own build is reproducible: two independent checkouts give the same
`OVMF.fd` (sha256 `e55f9314...cefa8198` at `gce-tdx-624ac419/baseline-2026-12-22`).

## Security findings

The security findings have moved to [`notes/security/SECURITY.md`](notes/security/SECURITY.md), to keep
this README on build and reproduction. That document is the maintained copy: what Google changed
relative to upstream edk2 that matters for trusting GCP TDX, in Critical and Review tiers, each linked
to its `PATCHES.md` ledger entry. Supporting detail lives alongside it in `notes/security/`.

## Progress

As of 2026-12-26, against `gce-ovmf-tdx-624ac419.fd` (sha256 `d5023259...0effb`). Details and
evidence for every row: `PATCHES.md`.

<!-- progress:begin -->
```
████████████████████████████████████████
█ byte-identical rebuild                      118 / 119  (99%)
▓ built from source, not yet byte-identical     1 / 119  (1%)
░ known behaviour gap (no source yet)           0 / 119  (0%)
```

Per-module status and reasons: `notes/module-status.txt`; regenerate with `tools/progress.py`.
<!-- progress:end -->

<!-- metrics:begin -->
Not yet byte-identical: 1 modules, **18121** differing bytes (-76191), **1** of 180 functions not exact (-3), **167** of 180 in place (-451), order 100.0% (as of 2026-12-25T21:30Z; per module: `notes/metrics.md`, history: `notes/metrics.csv`).
<!-- metrics:end -->

**Byte-identical**: the rebuilt module equals Google's (or does once relocated to its flash address).
**Built from source, not yet byte-identical**: rebuilt from our source but not yet byte-matched; each
non-exact function (count above) is a possible behaviour difference until it matches. **Known behaviour gap**:
a piece of Google behaviour we have identified but not yet written.

The whole image already reproduces exactly: `make baseline` builds from source, takes Google's copy of
every module that is not yet byte-identical, and gets the target's sha256.

| Area | Status |
|---|---|
| Exact-hash baseline (`make baseline`) | **IDENTICAL**: our build plus the target's sections for the modules not yet byte-identical (now one, QemuFwCfgAcpiPlatform) gives the target's SHA-256; the only binary stand-in left is Csm16 (SeaBIOS) |
| Base | edk2-stable202302 (`f80f052277`), 501 commits on `goog-repro`, published at github.com/lockboot/edk2 (milestone tags `gce-tdx-624ac419/*`) (backports, GCE changes, layout, crypto) |
| Toolchain | Identified and pinned: LLVM trunk of 2026-07-17 (Chromium snapshot 24-init-211), NASM 3.01, iasl 20250807, CLANGDWARF DEBUG `-Oz`, no LTO |
| Image layout and assembly | Done: FD/FV layout file for file; GenFv and LZMA reproduce the target from its own files |
| Modules, PE level (`make compare`) | 118 of 119: 103 byte-identical, 15 XIP PEIMs identical once relocated to the target's address (SecMain, PvUefiPei, PcdPeim, DxeIpl, ...). Left: QemuFwCfgAcpiPlatform, one function (InstallQemuFwCfgTables, +2 bytes) whose size shifts the 11 functions after it |
| Modules, FFS level (`tools/ffscompare.py`) | 122 of 124 identical; the two left are QemuFwCfgAcpiPlatform and the compressed DXE volume that contains it |
| ResetVector / SEC metadata | Byte-identical (U9, U10) |
| Crypto (BoringSSL under BaseCryptLib) | Every crypto function identical in SecMain, Tcg2Pei, Tcg2Dxe, TdTcg2Dxe (B11) |
| GSetup (GooglePkg) | Byte-identical from source (G20) |
| PvUefiLib (host calls, linked into 11 modules) | Reconstructed from source (G21); every module that links it is byte-identical |
| PvUefiRuntimeDxe (GooglePkg) | Byte-identical from source (G23) |
| PvUefiPei (GooglePkg) | Byte-identical from source, once relocated to its XIP address (G22) |
| TrEEAcpi (Google TPM2 ACPI driver) | Byte-identical from source, including its compiled ACPI table (G6) |
| Csm16 (SeaBIOS 1.8.2-google) | Binary stand-in; source requested from Google (below) |
| Dynamic PCD set | Done: both PCD databases byte-identical (B7); GCE-only PCDs named by us |
| Scaffolding to untangle before release (ours) | Matches the image's bytes but is not how Google's source would read: inline-asm bodies for 5 functions with the faithful C kept beside them (G265, G267), the static-helper placement of PvUefiIsConfidential (G263), AutoGen line-count placeholder declarations (PvUefiLib.inf, BdsDxe.inf G266), PvUefiRuntimeDxe's .bss symbol-ordering file (G241) and 15 per-module library-order rules in BaseTools |
| SVSM support (U11) | Observed: upstream SVSM library and SVSM vTPM backported by Google; not yet applied |
| Library set | Observed (B13), not yet applied |

Google's firmware binaries (`images/`) and the modules extracted from them (`modules/`) are kept
locally and gitignored; they are never committed (see Provenance for where they come from and
`SHA256SUMS` for their hashes). The edk2 tree is the submodule `edk2` (github.com/lockboot/edk2,
branch `goog-repro`). The write-up, threat model and findings live in `NOTES-GOOG-EDK2.md` (this directory). The reproduction plan is in `REPRODUCE.md`; every patch applied to the edk2 tree (`./edk2`, branch `goog-repro`), with origin and evidence, is in `PATCHES.md`. The host-call library `PvUefiLib` (GooglePkg, no source) is outlined from the binary in `PVUEFI.md`. Build with the `Makefile` (`make image`, `make build`, `make compare`, `make asmdiff`). `make baseline` assembles an image with the target's exact SHA-256 from our build plus the target's sections for the modules not yet reproduced; the list of those modules (`out/<toolchain>/baseline-blobs.txt`) is the progress metric (see `PATCHES.md`, "Exact-hash baseline").

Point a disassembler (Binary Ninja, Ghidra, IDA) at the files in `modules/`: they are plain PE32
(TE/PE) EFI images and open directly. The whole-image `.fd` files have their DXE drivers inside
LZMA-compressed firmware volumes, so a disassembler opened on the raw `.fd` sees only the uncompressed
SEC/PEI outer volume; use the extracted modules for the DXE code.

## Open request: SeaBIOS source for the CSM blob (follow-up)

Every GCE OVMF image embeds a SeaBIOS binary as the legacy-BIOS CSM (`OvmfPkg/Csm/Csm16/Csm16.bin`,
FFS `1547B4F3-3E8A-4FEF-81C8-328ED647AB1A`, 128 KiB), and it is inside the measured firmware: on TDX
it is part of what MRTD covers. SeaBIOS is LGPLv3, so distributing the binary obliges Google to make
the corresponding source available. As far as we can find, it is not published, and without it this
part of the image cannot be reproduced from source.

Evidence:
- The blob identifies itself as `SeaBIOS (version 1.8.2-google)`: a Google build of SeaBIOS 1.8.2
  (2015), modified (strings such as `Sending Seabios boot VM event.`, `Use SMBios Tables from Seabios`,
  `Acpi comparison. Using Seabios tables` look GCE-specific; to confirm against upstream 1.8.2).
- The version string does not identify the source: the TDX image (`624ac419...`) and the SNP image
  (`3cf4e1fe...`) both say `1.8.2-google` but carry different binaries (~65 KB of 128 KB differ).
  - TDX image: sha256 `624f4e8686b611ac8e87e0183544d368e0ddf8f79ea8eb61f1d72e25ea5ee8ec`
  - SNP image: sha256 `dbe93dad9d6c916c6870de2054561611d2fffb1882c1441f35147c896f6a6b77`
- Published images: 47 `.fd` in `gs://gce_tcb_integrity/ovmf_x64_csm/` (2024-05-06 .. 2026-12-10),
  all `ovmf_x64_csm`, i.e. all with the CSM.

What to ask for: the exact SeaBIOS source (tree or patches on 1.8.2), build configuration (`.config`)
and toolchain for each Csm16 shipped, keyed to the images above, so the blob can be rebuilt and
compared. Also worth asking why a CSM (legacy BIOS boot) ships at all in images used for
Confidential VMs, which boot UEFI only; dropping it would remove the blob from the trust base.

Extraction for reference: `python3 -I tools/extract-blobs.py <image.fd> <dir>` writes
`<dir>/OvmfPkg/Csm/Csm16/Csm16.bin`.

## Provenance

Downloaded from Google's public transparency bucket `gs://gce_tcb_integrity/ovmf_x64_csm/`
(https, no auth). The name is the SHA-384 the firmware is endorsed under. Build time and Google's internal
changelist (CL) come from each image's endorsement, `<name>.fd.signed` (`python3 -I tools/endorsement.py`);
the endorsement's commit field is empty in all 47 published images, so the CL is the only source
identifier. Nearest earlier release: `ccbdef3b...` (built 2026-07-24, CL 953203955), whose .text is
identical to the TDX target's in 74 of 117 modules.

| File | Booted under | Bucket object | Built (endorsement) | Google CL |
|---|---|---|---|---|
| `images/gce-ovmf-snp-3cf4e1fe.fd` | n2d SEV-SNP (our 2026-11 capture) | `3cf4e1fe...b34b3b3.fd` | 2026-10-16T22:14:59Z | 1001116247 |
| `images/gce-ovmf-tdx-624ac419.fd` | c3 (Shielded and TDX; our c3 captures) | `624ac419...4b280fb1.fd` | 2026-07-31T09:52:02Z | 957008435 |
| `images/svsm/*.igvm` | SNP + SVSM (ephemeral vTPM) | `ovmf_x64_csm/svsm/<meas>.igvm` |

The two `.fd` are different releases but structurally identical: same 117 modules, each carrying both the
SNP (`AmdSevDxe`, `Tcg2Dxe`) and TDX (`TdxDxe`, `TdTcg2Dxe`) drivers.

## Audit targets (extracted to `modules/{snp,tdx}/`)

The firmware -> stage0 measurement link rests on these; the rest are context.

- `DxeCore` - owns LoadImage/dispatch; must route every load through the measure hook
- `SecurityStubDxe` - Security2 arch protocol: measure + (host-delegated) Secure Boot verdict
- `Tcg2Dxe` / `TdTcg2Dxe` - compute the hash and extend PCR / RTMR
- `PvUefiPei` / `PvUefiRuntimeDxe` - the host (hypervisor) call interface
- `QemuKernelLoaderFsDxe` - fw_cfg (host) kernel/initrd load path
- `BdsDxe`, `PlatformPei`, `PlatformDxe`, `AmdSevDxe`, `TdxDxe`, `Tcg2Pei`, `Tcg2PlatformDxe`, `UiApp` - context

## Integrity

`SHA256SUMS` covers every file here. The `.fd` hashes also appear in `NOTES-GOOG-EDK2.md`.

## Tooling

- `tools/fvscan.py` - list modules / build paths in a `.fd`, or diff two images
- `tools/extract-modules.py <image.fd> <outdir> <Module>...` - extract named modules as PE32
- `tools/hlil.py <module.txt> funcs|at|body|callers|calls` - navigate a Binary Ninja HLIL text export
