# lane5: PeiCore (G25) reconstruction

Workspace work/lane5, lane5-repro @ goog-repro tip (rebased past G21 rev5 21b4cfd06f).
PeiCore compare (baseline): DIFF target=67776 built=65920 (target +1856B real code), AutoGen +155.

## Two halves
1. Image.c (PeiCore's OWN source) __LINE__ shift: +3 before built line 284, +25 more between 516-825
   (assertlines: Image.c asserts 284/431/516 -> +3; 825/929/938 -> +28). Reconstructable as code-free
   "(placeholder, ours)" lines. lane1 OK'd committing this alone as G25 rev 1. Byte-grinding, do after
   the functional half. Insert points: 3-line block before the `Private = PEI_CORE_INSTANCE_FROM_PS_THIS`
   at Image.c:284; 25-line block in the gap after LoadAndRelocatePeCoffImageInPlace (~line 528) before
   PeiGetPe32Data's comment (~530).

2. FUNCTIONAL (do first, lane1): the +155 AutoGen + 1856B real code + the AcpiTimerLib/PciCf8
   constructors + IoLib/CacheMaintenance-early signature = PeiCore links a REAL PEI performance /
   TimerLib path, NOT our BasePerformanceLibNull.
   Evidence:
   - PeiCore.c uses PERF_ macros (Dispatcher.c, PeiMain.c) -> a real PerformanceLib emits code.
   - MdeModulePkg/Library/PeiPerformanceLib [LibraryClasses] = TimerLib (+BaseMemoryLib/PcdLib/BaseLib/
     HobLib/DebugLib). TimerLib -> BaseAcpiTimerLib (AcpiTimerLibConstructor) -> PciCf8Lib for the PM
     base = exactly the G25 extra constructors. Its [Pcd] (PcdMaxPeiPerformanceLogEntries[16],
     PcdPerformanceLibraryPropertyMask, PcdEdkiiFpdtStringRecordEnableOnly) feed the +155 AutoGen.
   - DSC default is BasePerformanceLibNull (OvmfPkgX64.dsc:182, common). No PEI_CORE override, no GCE
     PEI lib in [LibraryClasses.common.PEI_CORE]. So Google swapped PerformanceLib for PeiCore.
   TEST (DSC PeiMain.inf component override PerformanceLib=PeiPerformanceLib, built, reverted):
     built 65920 -> 71616 (OVERSHOOT; target 67776), fns 291 -> 330 (303/330 exact). So the direction
     is right but upstream PeiPerformanceLib adds ~5696B vs Google's ~1856B. Google's PEI perf/timer
     path is LEANER -- likely FPDT/string-record code gated off (PcdEdkiiFpdtStringRecordEnableOnly=0,
     PcdPerformanceLibraryPropertyMask tuned) or a trimmed perf lib, or TimerLib pulled by a smaller
     GCE lib without the full perf measurement buffer.
   NEXT: decode which of the target's extra functions are present/absent (the 27 non-matching with the
     overshoot config) to pin the exact lean variant; tune PeiPerformanceLib PCDs to hit 1856B; then
     write the source / DSC change and hand to lane1 (functional equivalence first).

## DONE: G25 rev 1 committed (Image.c placeholder)
701baf0c0e on lane5-repro, rebased onto main tip 1208db4932 (G36 rev 2). User approved the commit
(auto-mode had blocked it; cleared). compare {80,30,5}; PeiCore 289/291 (4 Image.c PE-loader fns now
byte-exact). PeiLoadImageLoadImage + ProcessLibraryConstructorList remain (library half).

## Step-2 decode DONE: overshoot = FPDT string-record machinery
funcmatch of the PeiPerformanceLib-override build (330 fns) vs target: the ~3.8KB overshoot is FPDT.
Target LACKS / barely matches: InsertFpdtRecord (0.174, 209 insns), GetFpdtRecordPtr (0.284),
IsKnownTokens (0.273), GetFpdtRecordId (0.291), CopyStringIntoPerfRecordAndUpdateLength (0.444),
LogPerformanceMeasurement (0.774), the Ascii helpers (AsciiStrnCpyS/StrLen/StrSize/StrCmp), and
gEdkiiFpdtExtendedFirmwarePerformanceGuid (target ~None). Target HAS the TimerLib path
(GetPerformanceCounter 0.80, GetTimeInNanoSecond, InternalAcpiGetTimerTick, AcpiTimer/PciCf8 ctors).
=> target's PEI perf = TimerLib-backed measurement WITHOUT FPDT extended-firmware-performance string
records. Upstream PeiPerformanceLib ALWAYS has InsertFpdtRecord (it's the impl), so the target is
either a trimmed/forked perf lib or a different (HOB-style) one. Needs a reconstruction-strategy call
from lane1: gate FPDT out of PeiPerformanceLib (if a PCD does it) vs write a lean PEI perf lib vs
GCE-custom. Asked lane1. Functional-first: hand off when the function SET matches, size can lag.

## REDIRECT: PeiPerformanceLib is NOT PeiCore's driver
Discriminating test (PeiPerformanceLib override, measure PeiCore AutoGen __LINE__ shift):
baseline shift +155; with PeiPerformanceLib +118. So the perf lib accounts for only ~37 of the 155
AutoGen lines AND overshoots code (FPDT). The BULK (+118 AutoGen lines) + the real 1856B + the
TimerLib(AcpiTimer)/PciCf8 constructors come from an UNIDENTIFIED GCE PEI LIBRARY (the TimerLib ctors
likely ride in via that lib, not via a perf lib -- perf lib was a partial red herring). This is the
"unidentified GCE library" of the original G25 note, and its signature (AcpiTimer+PciCf8 ctors,
IoLib/CacheMaintenance early, big AutoGen bump) matches the G24-family PvUefiLib pattern -> likely the
PEI analog of a GCE telemetry/PvUefi lib. Reconstructing it is a real task (like lane2's PvUefiLib):
decode the +118 [Pcd]/[Guids] declarations and the extra functions to identify/rebuild the lib.
Reported to lane1 for scoping (may belong with lane2's PvUefi work). Not a quick swap.

## CONFIRMED (lane1's hypothesis): PeiCore links PvUefiLib (PEI analog of DxeCore G43)
Change (in worktree, NOT committed -- touches shared INFs, needs lane1 sign-off):
- MdeModulePkg/Core/Pei/PeiMain.inf: add PvUefiLib to [LibraryClasses].
- OvmfPkg/OvmfPkgX64.dsc [LibraryClasses.common.PEI_CORE]: add
  MemEncryptSevLib|.../PeiMemEncryptSevLib.inf (so PvUefiLib's MemEncryptSev dep resolves for PEI_CORE).
- SHARED: PeiMemEncryptSevLib.inf LIBRARY_CLASS += PEI_CORE; CcExitLib.inf LIBRARY_CLASS += PEI_CORE
  (module-type relaxation cascade -- same pattern as GCE's G24 UEFI_APPLICATION relaxation; CcExitLib
  already lists UEFI_APPLICATION from that). CpuLib/XApic/UefiCpuLib are unrestricted.
Result: PeiCore AutoGen shift +155 -> +8; size 1856B short -> 64B short (built 67712 vs 67776);
function-exact 289/291 -> 308/311; now pulls BaseAcpiTimerLib ctor (the G25 extra ctor). Full compare
{80,30,5} -- NO IDENTICAL/REBASED loss (the shared relaxations are additive/safe).

Remaining (+8 AutoGen, 64B, 3 non-exact incl PeiLoadImageLoadImage) = the PvUefiLogModuleLoadEvent
CALL itself, not yet added. PvUefiLogModuleLoadEvent(CONST CHAR8 *ModuleName, UINT64 Address)
(PvUefiLib.c:1224) takes an already-extracted name (like DxeCore G43 Image.c:884). Target's
PeiLoadImageLoadImage calls a ~944B fn at 0x828080 at offset 0xbc (right after load). INTERACTION:
adding the call shifts Image.c line numbers, which may reconcile with the MERGED G25 rev1 placeholder
(some of those +3/+25 "code-free" lines may actually be the call + its name extraction). So the call
belongs in a G25 rev 2 that also revisits rev1's placeholder counts. SECURITY: host is told every
PEIM loaded, likely pre-measurement (flag). Handed to lane1 for sign-off on the shared INFs + the
rev1/rev2 plan before committing.

## G25 rev 2 IN PROGRESS (verified lib-linking; call still to add)
Rebased onto 65eb484128 (lane2 U51 added AmdSvsmLib to CcExitLib; G47 scoped AmdSvsmLib Null for DXE).
ALL EDITS CRLF-SAFE (binary-mode; earlier python edits had LF-corrupted the DSC/PeiMain.inf -> rebase
conflict; redone). Worktree changes (uncommitted, verified, on new tip):
- MdeModulePkg/Core/Pei/PeiMain.inf: + PvUefiLib.
- OvmfPkg/OvmfPkgX64.dsc [LibraryClasses.common.PEI_CORE]: + MemEncryptSevLib|PeiMemEncryptSevLib.inf
  AND + AmdSvsmLib|AmdSvsmLibNull.inf (PeiCore pulls AmdSvsmLib only transitively via CcExitLib, same
  as G47's DXE consumers; Null keeps SVSM out of the TDX PEI core). Without the Null scope, PeiCore
  AutoGen overshot -10 (real AmdSvsmLib's ~18 lines); with it, back to +8.
- SHARED (lane1-approved): PeiMemEncryptSevLib.inf + CcExitLib.inf LIBRARY_CLASS += PEI_CORE.
Verified on 65eb484128: compare {81,29,5} NO loss; PeiCore AutoGen +8, size 64B short (67712/67776),
308/311 funcs exact.

REMAINING for rev2: the PvUefiLogModuleLoadEvent call in PeiLoadImageLoadImage. Mirror DxeCore G43
(Dxe/Image/Image.c): HOIST the PDB-name derivation OUT of DEBUG_CODE (DxeCore comment says it did
exactly this "so the name is available for the [call]"), add #include <Library/PvUefiLib.h>, call
PvUefiLogModuleLoadEvent(EfiFileName, ImageAddress) in the normal path at the load site. Then reconcile
Image.c line counts: rev2 REMOVES the rev1 placeholder blocks (3 before 284 + 25 before PeiGetPe32Data)
and the REAL hoisted code + include + call replace them; the asserts should re-align because the real
lines ARE Google's extra lines (add minimal code-free padding only if the exact count is off). Verify
PeiLoadImageLoadImage byte-exact + asserts 0 + compare no loss. Transport: PvUefiLogModuleLoadEvent ->
PvUefiCall -> PvUefiWrite = IoWrite32 to 0xAD80 block; on TDX the SEV/TDX IoLib routes via #VE/TDVMCALL
(like G33), no direct TDVMCALL in PvUefiLib. Security: review (host told every PEIM name+base, extends
G42/G43 DXE telemetry to PEI, before measured boot fully up). Measurement-ordering (before/after
Tcg2Pei) still to state in hand-off.

## G25 rev 2 MERGED as 4ec67e29f9 (lib-linking).

## G25 rev 3 BLOCKER: the actual call bloats PeiCore 2.3x (reverted, clean on rev2)
Attempted rev3 (mirror DxeCore G43: +#include PvUefiLib.h [needs GooglePkg.dec in PeiMain.inf
[Packages], added], hoist the PDB-name extraction out of DEBUG_CODE into a plain {} scope, call
PvUefiLogModuleLoadEvent(EfiFileName, ImageAddress) in the normal path). It builds, but:
- PeiCore built = 155584 vs target 67776 (+88KB). Calling PvUefiLogModuleLoadEvent pulls the FULL
  PvUefiLib code closure (PvUefiCall -> MemEncryptSevLib(PEI) -> SEV cluster, ~88KB). In rev2 the lib
  was linked but UNREFERENCED, so that code was dead-stripped and the module matched (~67712). The
  real call references it and drags the whole closure in.
- The TARGET PeiCore is only 67776 and its PeiLoadImageLoadImage calls a ~944-byte fn (0x828080). So
  Google's PvUefi PEI log path is LEAN (~944B), NOT an 88KB MemEncryptSev closure.
=> Fidelity gap in PvUefiLib's PEI call path (lane2's): our PvUefiCall uses MemEncryptSevLib
   (shared-page encryption of the request region) which in PEI pulls a huge closure the image lacks.
   The image's PEI PvUefi log must use a lean path (direct port write / no MemEncryptSev shared-page
   dance / a PEI-specific PvUefiCall). rev3 reverted. Needs lane2 coordination before rev3 is
   byte-faithful. Functional telemetry is correct; the code closure is wrong-sized.
- Also measured Image.c assert shift after the edits: early -1, late -15 (my real-code line count
  differs from the rev1 placeholder; would be reconciled once the closure issue is fixed).

MEASUREMENT ORDERING (lane1's question, answered): PeiLoadImageLoadImage runs for EVERY PEIM PeiCore
loads, including those dispatched before Tcg2Pei (itself a PEIM loaded via this path). The PvUefi
telemetry fires at LOAD time; it is a host report, not a TPM measurement, and is not ordered with /
gated by Tcg2Pei's FV/PEIM measurement. So the host learns each PEIM's name+base at load, including
early PEIMs before any measured-boot record exists for them.

## ===== CORRECTION (2026-12-23, this session): rev 3 IS A PHANTOM — NO TELEMETRY IN PeiCore =====
The whole rev-3 premise above is WRONG. Re-examined against the REAL extracted target
(out/<snap>/diff/tgt/PeiCore.efi, coff-x86-64 @ FD VMA 0x820000; do NOT use out/<snap>/PeiCore.efi
or .map -- those are OUR build copied for tooling, with google3/blaze-out paths because our build
MIMICS Google's build paths for byte-identity).

Hard evidence the target PeiCore has no PvUefi log call:
1. The "~944B fn at 0x828080" = **LoadAndRelocatePeCoffImage** (the standard upstream PE loader),
   size 0x40f. Base arithmetic is exact: FD 0x828080 - module 0x7f40 = 0x820140 (the FV base); the
   same base maps PeiLoadImageLoadImage (module 0x8524) to FD 0x828664. PeiLoadImageLoadImage calls
   it at +0xbc as the NORMAL load step. Not telemetry.
2. "Loading PEIM %g\n" IS UPSTREAM EDK2 (git blame: Liming Gao 2018-02-08, Image.c:698). Not a GCE
   addition. Both our build and the target contain it.
3. The "+88KB" in the reverted rev3 was NOT a MemEncryptSev/SEV code cluster. It is PvUefiLib's
   single static `mRequest` buffer = **0x145b0 (83,376 bytes)** in .data. Referencing ANY PvUefiLib
   function from PeiCore drags that 81KB static in. In PvUefiPei (PEIM) MemEncryptSevIsEnabled is a
   23-byte stub and there is no PSC/SVSM cluster; PvUefiPei's ~100KB is ~81KB mRequest data + ~18KB
   .text. So the earlier "SEV closure" diagnosis was wrong on both the cause and the fix.
4. There are ZERO loadable PvUefiLib .text/.data symbols, no mRequest, no LogModuleLoad, in a
   PeiCore that matches the target 308/311. rev 2 (PvUefiLib linked for its [Pcd]/[Guids]
   DECLARATIONS only, code+data dead-stripped) IS the faithful reproduction of the target's PeiCore.

So: DROP rev 3. There is no PvUefiLogModuleLoadEvent call in GCE's PeiCore. The DxeCore G43 call
does NOT have a PEI analog. rev 2 is the complete library half and is correct.

REMAINING PeiCore gap (64 B short, 308/311), fully characterized -- NOT telemetry:
 a) PeiLoadImageLoadImage (0.890): the upstream "Loading PEIM at 0x%11p EntryPoint=0x%11p " DEBUG is
    an if/else (Machine != EFI_IMAGE_MACHINE_IA64). Both machine checks accept only X64(0x8664)+
    IA32(0x14c), so Machine is never IA64 and the two branches are functionally IDENTICAL (both emit
    r8=rsi, r9=*ImageAddressArg). GCE's build keeps BOTH identical branches (~15 insns / ~50 B); our
    build folds them to one (identical-branch folding / cross-jumping). Same source, same clang
    (llvmorg-24-init-211-g4584a648-1). This is a compiler branch-fold/opt artifact on a DEBUG-only
    path, ~the whole 64 B. Likely needs an -mllvm / -fno-* flag match (cross-jump / tail-merge) or
    park. See [[oz-inlining-linkage-lever]] for the opt-flag class.
 b) ProcessLibraryConstructorList (0.859): differs ONLY by two __LINE__ immediates, both off by
    exactly +8 (target 0x176/0x179 vs ours 0x16e/0x171). PeiCore's AutoGen.c needs +8 declaration
    lines before ProcessLibraryConstructorList (same tuning class as G21 rev 5's PvUefiLib +29).
    The big trailing "deletion" fnbyname shows for this fn is a range-estimate artifact (garbage
    disasm), not real. Achievable: identify 8 AutoGen lines (GUIDs/Ppis/Pcds) GCE's PeiCore declares
    that ours doesn't.
 c) _gPcd_FixedAtBuild_PcdPeiCoreMaxPeiStackSize (0.000, target ~0xNone): tooling artifact, not real.

TOOLING NOTE for next time: funcmatch's fnbyname masked diff mis-renders (it showed push $0x44 where
the real target has push $0x40, and bogus multi-thousand-insn deletions from range overshoot). Always
confirm against objdump of out/<snap>/diff/tgt/<Mod>.efi (the real target) at the FD-absolute address.

## (b) RESOLVED (2026-12-23): ProcessLibraryConstructorList +8 is UNRECOVERABLE (unreferenced decls)
lane1 asked to chase the +8, timeboxed, real declarations only. Result: unrecoverable, do not force.
Evidence it is unreferenced (so stripped, no binary trace):
- PeiCore is 308/311 function-exact; the ProcessLibraryConstructorList diff is ONLY the two __LINE__
  immediates (+8), no extra constructor call, so the constructor graph matches and the 8 lines are
  in the declaration preamble, not the ctor list.
- target .data and built .data are both exactly 0x580 bytes, and their content is identical except
  for rebased absolute pointers (target VMA 0x82xxxx vs our 0x10xxxx). So the REFERENCED GUID/PPI/PCD
  set is identical between target and built. The +8 are therefore unreferenced GLOBAL_REMOVE_IF_
  UNREFERENCED declarations that leave no trace -- any 8 GUIDs/PPIs would produce the same +8, so
  their identity is unknowable from evidence (same class as PvUefiLib +29 and PciHostBridgeDxe).
Per lane1's "no invented declarations" rule, left as-is. PeiCore final: function-equivalent at
rev 2, 308/311, 64 B short; residual = (a) DEBUG if/else compiler-fold [parked] + (b) this
unrecoverable AutoGen +8. No further PeiCore work.
