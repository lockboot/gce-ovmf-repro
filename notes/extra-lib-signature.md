# lane5: the shared "extra GCE library" signature

Task (from lane1): find the common cause of the link-order / AutoGen deltas in modules whose own
code already matches: ConPlatformDxe, DriverHealthManagerDxe, Shell (G24), TdTcg2Dxe,
Tcg2ConfigPei, Tcg2PlatformPei (+AmdSvsmLib, parked), PeiCore (G25). Turn as many IDENTICAL as
possible. Report before committing any change to a shared library's INF.

Workspace: work/lane5, branch lane5-repro @ goog-repro 278a78f03e.
compare baseline: {'IDENTICAL': 80, 'DIFF': 30, 'REBASED': 5}

## Method
`make asmdiff MOD=X` -> out/<clang>/diff/X.tgt.s + X.built.s
`python3 -I tools/funcorder.py <tgt.s> <built.s> out/<clang>/X.map --libs` -> target vs our link order.

## Placement artifact (IMPORTANT)
funcorder --libs places a lib by locating its functions (from OUR map) in each listing.
`FilterLibNull` and `BaseDebugPrintErrorLevelLib` show up in the OURS column but never in TARGET
for EVERY module -- including the byte-IDENTICAL control Tcg2PlatformDxe. So they are NOT real
differences; their functions are too short / non-unique to place in the target listing. Ignore
these two rows in every comparison.

## Confirmed signatures (artifacts stripped)
Control: **Tcg2PlatformDxe** is byte-IDENTICAL. Its target/ours order is the same, and DxeCcProbeLib
already sits EARLY (pos 8, right after PlatformDebugLibIoPort). So "early CcProbe" is a natural
outcome of some lib set, not always wrong.

**ConPlatformDxe (DIFF)** target vs ours, real diffs:
- DxeCcProbeLib: target pos ~9 (after PlatformDebugLibIoPort) vs ours ~18 (after DxeAcpiTimer).
- BaseIoLibIntrinsicSev before TdxLib in target; reversed in ours.
Note: ConPlatformDxe ALREADY links PvUefiLib (G24 a6f7c426cb) yet CcProbe is still late -> PvUefiLib
alone does not pull CcProbe early.

**DriverHealthManagerDxe (DIFF)**: same two diffs as ConPlatformDxe (CcProbe early, IoLib before Tdx).

**PeiCore (DIFF, G25)** target vs ours:
- BaseIoLibIntrinsicSev: target FIRST vs ours ~10.
- BaseCacheMaintenanceLib: target pos 3 vs ours ~18 (last-but-two).
Both IoLib + CacheMaintenance pulled very early in target. G25 note: also gains BaseAcpiTimerLib +
BasePciCf8Lib constructors (AcpiTimerLibConstructor), AutoGen +152.

## Working hypothesis
A GCE library with a CONSTRUCTOR (no surviving code of its own) sits early in discovery and lists
TimerLib + PciLib + IoLib + CacheMaintenanceLib (+ CcProbeLib) in its own [LibraryClasses]. Being
an early constructor lib, its deps sort early (reverse topo), which matches "IoLib/CacheMaintenance
early" and adds the TimerLib/PciLib constructors + AutoGen lines. Candidate = the PvUefi
feature/telemetry lib (lane2's PvUefiConfig.c stand-in) linked as PEI + DXE flavours.
Open: the exact INF edge / how Google scopes it to these modules but not the 80 IDENTICAL ones.

## Refined conclusion (liborder experiments)

liborder sim of ConPlatformDxe (ours) already contains ALL the "extra" constructors -- G24 did the
semantic work: PvUefiLib -> DxeMemEncryptSevLib pulls in the cluster
BaseUefiCpuLib/BaseXApicX2ApicLib/CcExitLib/BaseCpuLib/BaseCacheMaintenanceLib + the
DxeAcpiTimerLib / DxePciLibI440FxQ35 / DxeCcProbeLib constructors. So the modules are NOT missing
libraries. What remains is TWO things only:

1. **Link order** of DxeCcProbeLib (and, in PEI modules, BaseIoLibIntrinsicSev +
   BaseCacheMaintenanceLib). Ours sorts DxeCcProbeLib's CONSTRUCTOR late (~#20, with the
   PvUefi/MemEncryptSev/Pci/Timer constructor group); the target sorts it early (~#9, right after
   PlatformDebugLibIoPort's constructor). This is a BaseTools constructor-ordering difference, not a
   missing/extra edge:
   - IoLib->CcProbe edge is UPSTREAM (edk2 7012cb73c4 "Probe Cc guest in BaseIoLibIntrinsicSev"),
     so our graph is correct. BaseIoLibIntrinsicSev is CcProbe's only consumer in these DXE graphs.
   - `--drop BaseIoLibIntrinsicSev:CcProbeLib` deletes CcProbe entirely -> wrong (target has it).
   - `--noctor DxeCcProbeLib` moves it up but not to the target slot.
   - IoLib (no ctor) sorts by pure dependency (target #1); CcProbe (has ctor) sorts by the
     constructor-aware pass, which is where ours and the target diverge.
   - Control Tcg2PlatformDxe (IDENTICAL): smaller graph (no UefiBootManagerLib/PvUefiLib), so
     CcProbe's constructor naturally lands early (#8) and matches. The big graph in the G24 family
     pushes it late.

2. **Residual AutoGen lines**: G24 reduced the +117 to ~28 unexplained; those are the GCE
   feature/telemetry lib (PvUefiConfig stand-in) not yet pinned. TdTcg2Dxe +157, PeiCore +152,
   Tcg2*Pei +109 have their own extra refs (Tcg2*Pei also link AmdSvsmLib -> parked).

## Bottom line
Every one of these modules' OWN CODE matches; the DIFF is purely (a) DxeCcProbeLib constructor
ordering + (b) AutoGen line count. That is BYTE-EXACTNESS, which the charter ranks below coverage.
Fixing (a) means changing a shared lib's constructor behaviour/INF (DxeCcProbeLib / BaseIoLibIntrinsicSev)
-> requires lane1 sign-off AND risks the 80 IDENTICAL modules. Recommend: characterize + park as
"not byte-reproduced" (like TdxDxe G16) unless byte-exactness is now the priority.
