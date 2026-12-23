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

## Resume here (integrator, 2026-12-23, after G25 rev 2 merged as 4ec67e29f9)

State: rev 1 (Image.c placeholders) and rev 2 (PeiCore links PvUefiLib; PEI_CORE mappings
MemEncryptSevLib->PeiMemEncryptSevLib, AmdSvsmLib->Null; PEI_CORE LIBRARY_CLASS on
PeiMemEncryptSevLib/CcExitLib) merged. PeiCore 308/311, AutoGen +8, 64 B short (67712/67776).

Rev 3 (the PvUefiLogModuleLoadEvent call in PeiLoadImageLoadImage, mirroring DxeCore G43) is
functionally right but pulls an ~88 KB MemEncryptSevLib closure through PvUefiCall (PeiCore
155584 B). The target's PeiCore calls one ~944 B function at 0x828080. Leads:
1. PvUefiPei (G22) calls PvUefiLib from PEI and builds lean. Compare its link map/closure with
   rev 3 PeiCore: which MemEncryptSevLib instance/mapping (PEIM vs PEI_CORE) or compiled-out SEV
   branch keeps it small? The rev 2 PEI_CORE MemEncryptSevLib mapping may be what to revisit.
2. Size paradox: rev 2 without the call is already within 64 B, yet the target has the ~944 B
   function. So the target lacks ~880 B we build. Find it; fnbyname 0x828080 against PvUefiPei's
   PvUefiLogModuleLoadEvent/PvUefiCall to see whether it is those, inlined.
Fallback: if unresolved within a session, commit the call functionally if the from-source PEI FV
still fits, recorded as byte-blocked by the PEI closure; otherwise park with these notes.
Measurement ordering (for the row): the report fires at load time for every PEIM, including
those loaded before Tcg2Pei; it is not ordered with or gated by measurement.
