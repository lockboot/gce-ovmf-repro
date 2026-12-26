# SEV-SNP / SVSM functional-equivalence scope (for lane1 → user)

Scope only; nothing applied. Modules (module-status "parked"): AmdSevDxe, SecMain,
CpuMpPei EDADEB9D + CpuDxe 1A1E4886 (MP copies), BootScriptExecutorDxe, IoMmuDxe,
FvbServicesRuntimeDxe, Tcg2ConfigPei, Tcg2PlatformPei, TpmMmioSevDecryptPei (+ the
SVSM vTPM also shows in Tcg2Dxe, already a lane2/lane3 module).

## 1. Upstream commit series (dependency order) — all reachable in local history

Legend: IN = ancestor of goog-repro; OUT = not applied; DONE(adapted) = functionality
present via a different commit.

CcExitLib base (prereq, already present):
  a89f558d3c IN   rename VmgExitLib→CcExitLib
  765ba5bf05 IN   CcExit API prefix
  c01622057c IN   CcExit move X86 instr code
Core SVSM (all OUT — this is the parked gap "U11"):
  8ccbf075f0 OUT  MdePkg/Register/Amd: SVSM info          → U43
  c0bf953fe8 OUT  MdePkg/BaseLib: VMGEXIT-for-SVSM         → U44
  30d274e354 OUT  UefiCpuPkg/AmdSvsmLib: create (base)     → U45
  6ced1e91ef OUT  OvmfPkg/AmdSvsmLib: create (real inst)   → U46
  ee89b59430 OUT  MpInitLib: AmdSvsmSnpVmsaRmpAdjust       → U47
  b505f11f39 OUT  AmdSvsmLib: SVSM_CORE_PVALIDATE          → U48
  28fecae8a3 OUT  AmdSvsmLib: create/delete vCPU           → U49
  a010681f74 OUT  MpInitLib: AP creation under SVSM        → U50
  47001ab989 OUT  CcExitLib: SVSM discovery                → U51
  fecf55a66a OUT  CcExitLib: drop special MMIO-to-APIC     → U52 [verify needed]
  5a67a2efa7 DONE(adapted as U9/U10, 624998ec2a): SVSM CAA page — SKIP re-applying
SVSM vTPM (all OUT; image HAS vTPM — see §boundary):
  fa74200c92 OUT  MdePkg/AmdSev: SVSM protocol call nums   → U53
  87d4cdd09e OUT  AmdSvsmLib: stub vTPM for non-VMPL0      → U54
  70f806ec23 OUT  MdePkg/AmdSev: vTPM call numbers         → U55
  40b4e190d3 OUT  AmdSvsmLib: SVSM vTPM protocol           → U56
  e868ece3c7 OUT  Tpm2DeviceLibDTpm: vTPM lib              → U57
  c2d8e92367 OUT  Tpm2DeviceLibDTpm: check SNP before lib  → U58
MSR fix:
  856bdc8eec OUT  CcExitLib: proper register filtering MSRs → U59

EXCLUDE (later upstream, NOT in the image — verified absent by strings, see §boundary):
  a72e6fe7ab/29477c2045 AmdSvsmQueryProtocol; 69ad229659 SVSM_UEFI_MM_PROTOCOL;
  891230f079/494674c99a AmdSvsmUefiMmRequest; 4bfc280b57 VirtMmCommunicationDxe;
  81b1ec18a5 CcExitLib XCr0 else-path.
VMSA 2MB-alignment pair (OUT): 3323359a81, 67a6f414aa. These were the IS_ALIGNED
conflict that stalled old U11; lane1 found U31 (5bdb091133) did not need them. Likely
still NOT needed for the SVSM VMSA path, but VERIFY against the image's MpInitLib VMSA
allocation during U47/U50 apply (they touch the same VMSA alloc code).

## 2. Image boundary (what GCE actually ships)
Strings sweep of the parked modules:
- vTPM PRESENT: "Found SVSM vTPM" / "Unable to allocate SVSM vTPM buffer" in Tcg2Dxe,
  Tcg2ConfigPei, Tcg2PlatformPei (from e868ece3c7). So the vTPM sub-series IS needed.
- PVALIDATE PRESENT in SecMain, AmdSevDxe, TpmMmioSevDecryptPei (b505f11f39).
- AmdSvsmLib.c present in SecMain, AmdSevDxe, CpuMpPei.0, CpuDxe.0.
- ABSENT: QueryProtocol, UefiMmRequest, VirtMm (0 hits anywhere) → cut is cleanly
  AFTER c2d8e92367/856bdc8eec, BEFORE the MM/QueryProtocol additions. The image's vTPM
  predates the QueryProtocol refactor.

## 3. Per-module gap after the backports (pure upstream vs GCE delta)
All GCE deltas on these modules are ALREADY reconstructed; the remaining gap is the
pure-upstream SVSM libraries. After U43–U59:
- AmdSevDxe        : pure upstream + G41 (PvUefiLogBootInfo, done). Gap closes.
- SecMain          : pure upstream SVSM (discovery+PVALIDATE); GCE #VE/CPUID done. Closes.
- CpuMpPei.0/CpuDxe.0 (MP): pure upstream SVSM VMSA/AP + G52 (PvUefi bit21 gate, done). Closes.
- BootScriptExecutorDxe: pure upstream (S3 VMSA via AmdSvsmLib). Closes.
- IoMmuDxe / FvbServicesRuntimeDxe: pure upstream SEV/SVSM page-state; GCE TDX path
  (MemEncryptTdx, G30) done. Closes.
- TpmMmioSevDecryptPei: pure upstream (SEV decrypt via SVSM PVALIDATE). Closes.
- Tcg2ConfigPei / Tcg2PlatformPei / Tcg2Dxe: pure upstream SVSM vTPM (Tpm2DeviceLibDTpm
  + AmdSvsmLib vTPM); GCE Tcg2 measurement deltas separate/done. Closes.
No NEW GCE delta expected on these for the SVSM part (the GCE-specific SNP bits — the
bit21 AP gate — are already G52). Confirm per module by compare after apply.

## 4. Conflicts / risk to the 86 identical+rebased modules
Shared libs changed by this series: CcExitLib (U51,U52,U59), MemEncryptSevLib (consumes
AmdSvsmLib PVALIDATE via U48), MpInitLib (U47,U50), Tpm2DeviceLibDTpm (U57,U58).
- New library dependency AmdSvsmLib is pulled into CcExitLib/MemEncryptSevLib/MpInitLib/
  Tpm2DeviceLibDTpm. The SVSM code is behind AmdSvsmIsSvsmPresent() (and SevSnp gates),
  so in consumers that never reference it clang -Oz should dead-strip it and leave .text
  unchanged — BUT adding the lib to a .inf can shift the AutoGen constructor list / link
  order for EVERY consumer, which is what breaks IDENTICAL. This is the main risk.
- Highest-risk identical/rebased consumers to re-verify after each shared-lib U:
  CcExitLib/MemEncryptSevLib — SecMain, PlatformPei, DxeCore, and the CPU modules (most
  already parked, but PlatformPei/DxeCore are IDENTICAL and link them indirectly);
  Tpm2DeviceLibDTpm — Tcg2ConfigDxe, Tcg2PlatformDxe, Tcg2Pei (some IDENTICAL).
- MpInitLib has TWO builds: MP (EDADEB9D/1A1E4886, parked, gets SVSM) and UP
  (280251C4/6490F1C5). The UP copies must stay unchanged — SVSM AP code should dead-strip
  there (no AP bring-up), but verify both after U47/U50.
- Method: cherry-pick one U at a time; after each that touches a shared lib, `make compare`
  and confirm no IDENTICAL/REBASED module regresses. If AutoGen/link-order shifts a
  consumer, pin lib order (as G24 did for IoLib-before-PvUefi) rather than abandon.

## 5. Effort estimate
~16–17 cherry-picks (U43–U59), a coherent upstream series, mostly clean. NOT novel
reconstruction — the GCE deltas are already done, so this is backport-and-verify.
- Likely-clean: the MdePkg/BaseLib/AmdSvsmLib-create commits (new files, additive).
- Conflict-prone: U47/U50 (MpInitLib VMSA alloc — the old-U11 IS_ALIGNED collision point;
  resolve by taking only this series' hunks, as U31 did), U51/U52/U59 (CcExitLib, which has
  GCE/U29 edits already), U57/U58 (Tpm2DeviceLibDTpm wiring into the GCE Tcg2 set).
- Dominant cost is the per-commit compare-verify on shared-lib consumers, not the picks.
Rough: 1–2 focused days for one lane; splittable (MdePkg+AmdSvsmLib core U43–U52 as one
block, vTPM U53–U58 as a second, independent after U46). Build must stay green and no
IDENTICAL/REBASED loss at each step.

## Project Oak / PvUefi host-side (user side-question)
NOTHING FOUND. No public Oak (guest stage0 or host/VMM) or other open source implements
the PvUefi interface (ports 0xAD80+4*reg / channel 0xAD90, magic 0x1C2198CB, feature
handshake, the request region, the variable/boot-info/module-load CallCodes). Oak stage0
is a non-UEFI Rust VM firmware and talks the fw_cfg/ACPI loader-command protocol (what I
reviewed for G19), not PvUefi. The "paravirtual UEFI variables" that search surfaces is
QEMU's own `uefi-vars` device (kraxel, QEMU 10.0, 2025) — a different mechanism (fw_cfg
`etc/hardware-info` discovery, no 0xAD90/magic). PvUefi is GCE-proprietary; its host side
lives in Google's VMM and is not public. To emulate it under QEMU for boot testing, the
host side would have to be written from our own PvUefiLib reconstruction (we now have the
full protocol: port map, magic/feature handshake, CallCodes, request layout, and the
PortIOCall TDCALL-streaming path) — there is no open implementation to borrow.
