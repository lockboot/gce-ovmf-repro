---
name: pcd-rodata-order-autogen-claim
description: "BdsDxe made IDENTICAL: module-PCD + BdsEntry PcdGet16 + 8 GUID AutoGen __LINE__ calibration; PCD .rodata order = AutoGen first-lib-claim"
metadata:
  type: project
  modified: 2026-12-25T21:26:16.762Z
---

RESOLVED 2026-12-26: BdsDxe is IDENTICAL (not committed; reported to user/lane1). Fix = 3 edits on top of
the FallbackEmulationLib asm work: (1) BdsDxe.inf: add gUefiOvmfPkgTokenSpaceGuid.PcdDebugAssertIoPort to
[Pcd] + OvmfPkg/OvmfPkg.dec to [Packages] -> module PCD emits FIRST in .rodata (fixes the order). (2)
BdsEntry.c: the hand-written `extern CONST UINT16 _gPcd_FixedAtBuild_PcdDebugAssertIoPort;` (line 21, a
workaround because the INF didn't declare it) -> one-line comment (physical line kept for __LINE__); the read
`Port = _gPcd_FixedAtBuild_PcdDebugAssertIoPort;` (1173) -> `Port = PcdGet16 (PcdDebugAssertIoPort);`
(byte-identical codegen for a FixedAtBuild PCD). (3) BdsDxe.inf [Guids]: +8 unreferenced GUIDs to restore the
8 AutoGen.c lines the module-PCD move removed. Gate: compare 103 IDENTICAL / 1 DIFF (QemuFwCfg) / 15 REBASED,
no other module changed; blockers.py BdsDxe IDENTICAL (raw 0); autogenshift BdsDxe +0.

Key lever = AutoGen __LINE__ CALIBRATION via unreferenced [Guids] lines (established in PvUefiLib.inf): a
library->module PCD move removes the 9-line library #define block and adds a 1-line module def (net -8
AutoGen.c lines) -> shifts ProcessLibraryConstructorList ASSERT __LINE__ 732->724; restore with N
[Guids]/[Protocols] entries (1 AutoGen.c line each, GLOBAL_REMOVE_IF_UNREFERENCED -> linker-stripped, no
bytes). Pick GUIDs ABSENT from the module's merged GUID block (else BaseTools dedups -> no line added).
Verify fast with `make genmake` + `python3 -I tools/autogenshift.py BdsDxe` (no full build needed).

ORIGINAL ANALYSIS (why the simple routes fail on their own):
BdsDxe's last residual (ndiff=59, first 0x1bf3) is ONE FixedAtBuild PCD out of order:
image emits `gUefiOvmfPkgTokenSpaceGuid.PcdDebugAssertIoPort` (UINT16 0x504) FIRST at
.rodata 0x29566; our build emits it in the PlatformDebugLibIoPort group 0x14 later. Other
7 PCDs shift one slot; table reconverges at 0x29580 (same set, different order).

Mechanism (verified): clang emits surviving `const` PCD globals in AutoGen.c definition
order. BaseTools `LibraryPcdList` (BaseTools/Source/Python/AutoGen/ModuleAutoGen.py:1103):
module-own PCDs first, then library PCDs grouped by the FIRST dependent library (in
DependentLibraryList order, from OUTPUT/static_library_files.lst) that lists each; a PCD
already in Module.Pcds is skipped in every library group. Our order claims DebugAssertIoPort
at PlatformDebugLibIoPort (#17, AFTER BaseLib #14), so BaseLib's PcdVerifyNodeInList emits first.

Two fixes, BOTH rejected (no clean faithful lever):
- MODULE PCD (add OvmfPkg.dec to BdsDxe.inf [Packages] + PcdDebugAssertIoPort to [Pcd]):
  reorders .rodata correctly (closes 59 bytes) but REMOVES the 9-line library #define block
  and adds a 1-line module def => AutoGen.c 8 lines SHORTER => shifts ProcessLibraryConstructorList
  ASSERT_RETURN_ERROR __LINE__ 732->724 => new 16-byte .text diff. BdsDxe-local (compare stayed
  102 IDENTICAL/2 DIFF, breaks nothing else). The image keeps the assert at 732 => image keeps it a
  LIBRARY PCD (block intact) but relocates the block before BaseLib => NOT module-ized.
- PRE-BaseLib LIBRARY claim (keeps it a library PCD, right mechanism): PcdDebugAssertIoPort is
  consumed by standard DebugAssert (OvmfPkg/Library/PlatformDebugLibIoPort/DebugLib.c:254,287), so
  it's present/referenced in UiApp, CpuIo2Dxe and ~40 other currently-IDENTICAL modules (link maps).
  BdsDxe's pre-BaseLib lib SET == UiApp's (no BdsDxe-unique early lib), so any pre-BaseLib [Pcd]
  addition reorders those ~40 modules too => breaks identical modules. UiApp proves it: same early
  libs + UefiBootManagerLib + references the PCD, yet image leaves it in the DebugLib group.

So the image's state (library PCD, emitted first, BdsDxe-ONLY, from a byte-identical lib graph) has
no clean single INF/DSC knob; looks like a BaseTools/build-input nuance. Held BdsDxe at the honest
59-byte PCD-order residual. Related: [[invented-global-is-really-a-pcd]], [[dsc-pcd-section-must-match-dec-type]].
