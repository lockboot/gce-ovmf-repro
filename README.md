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

What Google changed relative to upstream edk2 that matters for trusting GCP TDX, independent of
byte-for-byte reproduction. "Verified" means reconstructed from the image and confirmed by an
identical build of that code; "observed" means read from the image's code and strings but not yet
rebuilt. Each item links to its ledger entry in `PATCHES.md` (Security column: critical / review); the
per-module delta log there lists every difference from upstream found so far.

Critical:
- **Secure Boot verification is delegated to the host** (B13; reconstructed from source with PvUefiLib, G21). The image's
  `BaseCryptLib` PKCS#7, X.509 and Authenticode functions send the data to the hypervisor through
  `PvUefiLib` (I/O port 0xAD80 and a shared request buffer) and use its verdict; for Authenticode the
  guest's clock is sent along. UEFI variables are also served by the host. In the TDX threat model the
  host is untrusted, so the host decides what passes Secure Boot.
- **Host supplies the measured firmware version** (G21): PvUefiLib reads the host variable
  `FirmwareVersion` and builds the "GCE Virtual Firmware v%u" string, which Tcg2Pei extends into PCR0 as
  the CRTM version (G44) in place of the built-in version string, so the host chooses that PCR0 event.
- **TDX shared/private page conversion rewritten** (G30; reproduced): BaseMemEncryptTdxLib retries the
  MapGPA host call itself and re-accepts pages directly instead of through the memory-accept protocol;
  this code decides how guest memory is handed to and taken back from the host.
- **Host-visible request region** (B7; DxeIpl part reproduced, G29): PlatformPei publishes a fixed
  region at 0x1600000 (128 KiB) that DxeIpl maps shared next to the GHCB (no SEV encryption bit, or
  the TDX shared bit); every PvUefiLib request and reply
  crosses it.
- **GSetup** (G20; reconstructed, not yet byte-identical): enrolls PK, KEK, db, dbx, MokList and
  MokListX from files under `EFI\Google\GSetup` on a disk, and sets up boot entries, when PK is not set.
- **Boot separator measured into a different RTMR** (G31; reproduced): TdTcg2Dxe extends the
  ready-to-boot separator with index 2 instead of upstream's 1, so attestation verifiers built for
  upstream OVMF's RTMR layout will not match GCE's event log without adjusting.
- **SEV-SNP / SVSM code ships in the TDX image but is inert on a TD** (audit): every
  SEV path is gated by CPUID 0x8000001F or the #VC vector, neither of which leads into SEV code on a
  correctly configured TD. Verifiers should check that the measured TD configuration has CPUID
  0x8000001F's SEV/SNP bits clear. On the TD entry path nothing SEV-specific runs before the firmware
  knows it is a TD (reset vector and earliest SEC reviewed). Details:
  `notes/svsm-tdx-reachability.md`.
- **Host decides which TD memory SEC accepts** (G54; reconstructed): SEC accepts only unaccepted memory
  ranges the host flags (resource attribute bit 28) in the TD HOB, up to 2 TiB.
- **TdxDxe adds TDX features not in upstream** (G16; source reconstructed, functionally equivalent): at boot the
  firmware generates a TD report, shares a buffer with the host and asks the VMM for a TD quote
  (GetQuote), then unshares and frees the buffers, so the guest keeps nothing from the round trip. It
  also turns on TDX reduced-#VE mode and topology enumeration when TD features0 offers them, and checks
  the VMM's x2APIC ID configuration. About 275 lines of Google code inlined into the TDX DXE entry point.
- **Unreviewable binaries in the measured image** (B3, F4): the CSM (SeaBIOS) blob, and until they are
  rebuilt, PvUefiPei, PvUefiRuntimeDxe and TrEEAcpi.

Review:
- **Missing upstream security fixes** (U-v): the image has the January 2024 PixieFail fixes
  (CVE-2023-45234/45235) but not the May 2024 ones, CVE-2023-45236 (predictable TCP initial sequence
  numbers) and CVE-2023-45237 (weak network PRNG); the network stack is little used at boot.
  Also absent: `fecf55a66a` (SEV-ES/SNP #VC still lets the host emulate the local APIC page, U52-v).
  Present: both 2024 GHCI register-exposure fixes (`07c49d5d40`, `a1a6da80aa`, U42), so no TDVMCALL
  path exposes RBP to the VMM (an earlier version of this README said the CPUID path did; that was
  our build, not the image).
  Present, though missing from edk2-stable202302: `c212fec9cf` (U41), without which the SEV-SNP SEC
  pre-validation check never terminates a non-VMPL0 guest that has no SVSM. A plain
  stable202302 build of this firmware would carry that bug; GCE's image does not.
- **Host-controlled switches** read from fw_cfg into PCDs (B7; G11 verified):
  `etc/csm-boot`, `etc/disable-csm` (legacy BIOS boot in a confidential-VM image) and `goog/early-pci`;
  when the host sets `etc/csm-boot`, BDS also skips the UEFI platform-recovery and default-boot
  fallback after a failed boot (G24 rev 6);
  plus `etc/networking`, which decides whether the virtio-net driver loads (G5; reproduced).
- **Host-controlled ACPI PCI resource windows sit outside the attestation** (G19; confirmed end to end): the loader measures the ACPI blobs into RTMR0
  (EV_PLATFORM_CONFIG_FLAGS, "ACPI DATA") when they are downloaded, before the GCE commands
  AddPciHoles / AddPciRootStage1/2 patch host-supplied PCI MMIO windows and the allowlist from fw_cfg
  `etc/pci-crs-whitelist` (up to 11 root-bridge _CRS windows) into them, and the allowlist file is never
  measured. The allowlist entries are clamped to the PCI root-bridge windows the firmware configured
  (G19 rev 3), so they cannot widen beyond those, but those windows are themselves derived from host
  platform data (memory map, fw_cfg) outside MRTD. A malicious hypervisor can change the guest's PCI
  _CRS resources without changing the TDX measurement (GCE also logs these blobs to the vTPM, G60, but
  that leg is subject to the host-controlled G46 gate): TdTcg2Dxe does not re-measure the installed ACPI tables, and runtime-generated tables are
  not in MRTD. Lane3 reports the same gap was fixed in Google's Project Oak stage0 (project-oak/oak#5203;
  not verified here).
- **The host decides which TPM measurements happen** (G46, revs 1-3; reconstructed, policy exact):
  both Tcg2Pei (PEI) and Tcg2Dxe (DXE) check whether the host supplied a firmware version (PvUefi
  variable FirmwareVersion). If it did, PCR0 firmware-blob and POST-code events are skipped; if not,
  everything except GPT, PCRs above 6, the CRTM version and boot applications on PCR4 is skipped.
  Skipped events are not extended or logged, yet the call returns success. A malicious host can
  therefore steer the guest's TPM measured-boot record from the first PEI measurement on. (This is
  the TPM path; the TDX RTMR path, TdTcg2Dxe, has no such gate.)
- **PvUefi runtime calls after the OS starts** (G33; reconstructed): on a confidential guest the
  runtime variable services still go to the host. On TDX the request and response travel in the XMM
  registers of a TDVMCALL (no shared memory buffer; the host sees the contents, as with any host call);
  on SEV they cross I/O port 0xAD90 in the clear.
- **Every loaded module reported to the host** (G42, G43; reconstructed): DxeCore sends each image's
  name and load address to the hypervisor over the PvUefi interface as it loads.
- **Host-supplied measured-boot events** (U28; upstream): PlatformPei turns fw_cfg
  `opt/org.tianocode/sp800155evt/%d` files into SP800-155 platform-ID events for the TPM event log.
- **Host confines PCI MMIO allocation** (G36; reconstructed): PciHostBridgeDxe allocates 32-bit PCI
  MMIO only inside windows the host lists in fw_cfg `etc/pci-crs-whitelist`.
- **Host-driven ACPI table loader extended** (G19; observed): QemuFwCfgAcpiPlatform accepts new GCE
  loader commands from the host (PCI root/hole patching, byte dumps, compare-only), reads a PCI resource
  whitelist from fw_cfg, and rewrites the DSDT per PCI bus.
- **Host can enable DMA for every PCI device early** (G28; reproduced): when the
  host sets fw_cfg `goog/early-pci` to 1, PciBusDxe turns on bus mastering (plus I/O and memory
  decoding) for every PCI device during enumeration; PciBusDxe also keeps PCI bus numbers the host
  already programmed into bridges.
- **Host decides which NVMe disks the firmware uses** (G17; reproduced): Google NVMe controllers marked
  "not a boot disk" in a vendor-specific PCI capability are skipped by the NVMe driver.
- **Host-enabled boot-loader selection from disk contents** (G38; reconstructed): when the host offers
  a PvUefi feature bit, the firmware emulates shim's fallback loader: it reads `\EFI\<dir>\BOOTX64.CSV`
  from the first EFI volume and adds a boot option at the front of BootOrder for the file named there,
  checking only that its size and first 4000 bytes match `\EFI\BOOT\BOOTX64.EFI`; the label and load
  options come unchecked from the CSV. Secure Boot still applies when the image loads.
- **Host can stall and steer boot** (G24, G39; reconstructed): before starting a boot image the firmware
  writes to I/O port 0x504 and waits for the host's answer; fw_cfg `etc/csm-boot` / `etc/disable-csm`
  decide whether UEFI or legacy options boot; `etc/uefi-ignore-injected-kernel` switches off the legacy
  kernel loader that runs when Secure Boot rejects a `-kernel` image.
- **Confidential-computing detection** (G0, G10 verified): TDX detection uses a cached
  `TdIsEnabled()`, and the SEV attribute is probed from CPUID 0x8000001F and the SEV_STATUS MSR instead
  of the platform PCD.
- **Assertion reporting to the host** (G1; verified): ASSERT messages go to I/O port 0x504 and an
  assertion can reset the guest.
- TDX/SEV interface backports (U1, U6, U9, U10, G2, G4, G7), host-supplied measurement inputs (U2), the
  crypto implementation (BoringSSL, B6/B11) and the TPM configuration (B8, B12).

## Progress

As of 2026-12-23, against `gce-ovmf-tdx-624ac419.fd` (sha256 `d5023259...0effb`). Details and
evidence for every row: `PATCHES.md`.

<!-- progress:begin -->
```
██████████████████████████████▓▓▓▓▓▓▓▓▓░
█ byte-identical rebuild       89 / 119  (75%)
▓ functionally equivalent      27 / 119  (23%)
░ remaining                     3 / 119  (3%)   of which parked SEV-SNP/SVSM: 0
```

Remaining, in progress: PvUefiPei, PvUefiRuntimeDxe, QemuFwCfgAcpiPlatform.  
Parked (SEV-SNP/SVSM code, inert under TDX, Google's bytes kept): .  
Per-module status and reasons: `notes/module-status.txt`; regenerate with `tools/progress.py`.
<!-- progress:end -->

**Byte-identical**: the rebuilt module equals Google's (or does once relocated to its flash address).
**Functionally equivalent**: built from our source with every Google change in it reconstructed, not yet
byte-matched. **Remaining**: some behaviour still has no source.

The whole image already reproduces exactly: `make baseline` builds from source, takes Google's copy of
every module that is not yet byte-identical, and gets the target's sha256.

| Area | Status |
|---|---|
| Exact-hash baseline (`make baseline`) | **IDENTICAL**: our build plus the target's sections for 34 not-yet-matching modules; the only binary stand-in left is Csm16 (SeaBIOS) gives the target's SHA-256 |
| Base | edk2-stable202302 (`f80f052277`), 47 commits on `goog-repro`, published at github.com/lockboot/edk2 (milestone tags `gce-tdx-624ac419/*`) (backports, GCE changes, layout, crypto) |
| Toolchain | Identified and pinned: LLVM trunk of 2026-07-17 (Chromium snapshot 24-init-211), NASM 3.01, iasl 20250807, CLANGDWARF DEBUG `-Oz`, no LTO |
| Image layout and assembly | Done: FD/FV layout file for file; GenFv and LZMA reproduce the target from its own files |
| Modules, PE level (`make compare`) | 85 of 115 built modules: 80 byte-identical, 5 XIP PEIMs identical once relocated to the target's address (PcdPeim, ReportStatusCodeRouterPei, StatusCodeHandlerPei, S3Resume2Pei, DxeIpl) |
| Modules, FFS level (`tools/ffscompare.py`) | 79 of 124 identical (includes the binary stand-ins below) |
| ResetVector / SEC metadata | Byte-identical (U9, U10) |
| Crypto (BoringSSL under BaseCryptLib) | Every crypto function identical in SecMain, Tcg2Pei, Tcg2Dxe, TdTcg2Dxe (B11) |
| GSetup (GooglePkg) | From source, finishing: 109 of 131 functions exact, remaining differences are ordering (G20) |
| PvUefiLib (host calls, linked into 11 modules) | Reconstructed from source, functionally (G21); PvUefiPei and PvUefiRuntimeDxe in progress (G22, G23) |
| PvUefiRuntimeDxe (GooglePkg) | From source, functionally (G23; 126/150 functions match) |
| PvUefiPei (GooglePkg) | From source, functionally (G22; its own functions and depex byte-exact, 96/106 overall) |
| TrEEAcpi (Google TPM2 ACPI driver) | From source, functionally (G6); its compiled ACPI table is still overlaid from the target |
| Csm16 (SeaBIOS 1.8.2-google) | Binary stand-in; source requested from Google (below) |
| Dynamic PCD set | Done: both PCD databases byte-identical (B7); GCE-only PCDs named by us |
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
(https, no auth). The name is the SHA-384 the firmware is endorsed under.

| File | Booted under | Bucket object |
|---|---|---|
| `images/gce-ovmf-snp-3cf4e1fe.fd` | n2d SEV-SNP (our 2026-11 capture) | `3cf4e1fe...b34b3b3.fd` |
| `images/gce-ovmf-tdx-624ac419.fd` | c3 (Shielded and TDX; our c3 captures) | `624ac419...4b280fb1.fd` |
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
