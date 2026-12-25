# Library link-order: BaseTools-version hypothesis is FALSIFIED

Task (from lane1): test whether Google built with a newer BaseTools whose constructor-aware
topological sort reorders libraries, to explain the link-order inversion in 4 all-functions-exact
modules (ConPlatformDxe, DriverHealthManagerDxe, Shell -- "G24 family", TdxLib vs
BaseIoLibIntrinsicSev; PciHostBridgeDxe -- MemEncryptTdxLib 5th in target vs ~22nd in ours).

## Finding 1 (decisive): the sort algorithm did NOT change

`git diff edk2-stable202302..origin/master -- BaseTools/Source/Python/Workspace/WorkspaceCommon.py`
is the ONLY ordering-relevant diff, and the Kahn's-algorithm topological sort in
`GetModuleLibInstances` (the `SortedLibraryList` / `ConsumedByList` DAG, lines ~177-230) is
byte-identical between the two revisions. The only behavioural changes are:
  - NULL-library-class disambiguation: `LibraryClass.startswith("NULL")` ->
    `... and LibraryClass[4:].isdigit()` (so a class named NULL<digit> is a forced NULL instance,
    a class merely starting with "NULL" is not), and a `continue` skipping NULL instances when the
    consumer is itself a library;
  - a `GenerateDependencyDump` helper used only in an error message.
PlatformAutoGen.py diffs are renames/PCD-dedup, not ordering.

None of the libraries in these 4 modules are `NULL|...` forced instances (FilterLibNull is a normal
`RegisterFilterLib` class resolution, not `NULL`), so even that one behavioural change does not
apply here. => Building with newer BaseTools would produce the IDENTICAL library order to ours.
The hypothesis is falsified; do NOT swap/backport BaseTools for this.

## Finding 2: 2 of the 4 are NOT pure link-order -- they carry extra library code

asmdiff insn counts (target vs built):
  - PciHostBridgeDxe   15548 / 15548  (equal -> pure ordering)
  - Shell             146560 /146560  (equal -> pure ordering)
  - ConPlatformDxe      6758 / 6774   (ours +16)
  - DriverHealthManagerDxe 8774 / 8790 (ours +16)

## RETRACTED Finding 3 (was: target lacks two libraries) -- WRONG

Retracted after lane1's consistency check. funcorder does NOT place functions under 5
instructions ("they match anywhere"), and the filter stubs (FilterBeforeIoRead = 3 bytes) and
GetDebugPrintErrorLevel (7 bytes) are all tiny, so their `t: none` meant "unplaceable", NOT
"absent from target". Evidence: the linker maps (which list every symbol regardless of size) show
FilterBeforeIoRead / GetDebugPrintErrorLevel present in BOTH byte-IDENTICAL IoLib consumers
(SmbiosPlatformDxe @0x240/0x1adf, QemuRamfbDxe, VirtioBlkDxe) AND the G24-family modules
(ConPlatformDxe @0x2f3/0x1344, PciHostBridgeDxe @0x240/0x21bc). So Google's IoLib and
DebugPrintErrorLevelLib match ours globally; there is NO missing-library difference and nothing to
"remove" in a scratch build. (Map provenance, corrected by lane1: the google3/blaze-out
paths are NOT blob stand-ins. Our Makefile builds at Google's fixed workspace path
(WS := /build/work/<hash>/google3/blaze-out/...) on purpose, because the path leaks into the
binaries; extract-blobs.py now extracts only Csm16. So those .lib files are built from our source,
and the funcorder --libs order comparison is our genuine build order.)

## Finding 3' (superseded text kept for the record): target lacks two libraries our build links

`funcorder.py` (non --libs) shows these OUR symbols map to `t: none` (absent from the target):
  - RegisterFilterLib -> FilterLibNull: FilterBeforeIoRead/AfterIoRead/.../MsrRead... (~16 stubs)
  - BaseDebugPrintErrorLevelLib: GetDebugPrintErrorLevel
Our DSC (OvmfPkgX64.dsc:247) resolves DebugPrintErrorLevelLib ->
MdePkg/BaseDebugPrintErrorLevelLib; RegisterFilterLib -> MdePkg/RegisterFilterLibNull
(MdePkg.dsc:135); BaseIoLibIntrinsicSev.inf [LibraryClasses] lists RegisterFilterLib, so IoLib
calls the filter stubs and pulls FilterLibNull into every IoLib consumer.

The target contains NEITHER. So Google's image was built with an IoLib that does not call the
RegisterFilter hooks (custom/disabled; the MdePkg filter instrumentation is 38c8be123a, 2021-04,
so this is NOT simply pre-stable202302), and a DebugPrintErrorLevelLib that emits no out-of-line
`GetDebugPrintErrorLevel` (a Null/const instance that const-folds the PCD inline).

Note our BaseIoLibIntrinsicSev.inf ALREADY has `[LibraryClasses.X64] TdxLib`, so the
IoLib->TdxLib edge is present in our build; the TdxLib/IoLib and MemEncryptTdxLib position
differences fall out of the DIFFERENT consumer graph once FilterLibNull / BaseDebugPrintErrorLevel
are removed (the sort is insertion-order sensitive: `for LibraryClassName in LibraryInstance` over
a dict in first-encounter order, `Q.insert(0,...)` / `Q.pop()`).

## Recommended next step (needs lane1 approval -- shared libraries + DSC)

Do NOT touch BaseTools. In a scratch build, (a) resolve RegisterFilterLib so IoLib emits no filter
calls / pulls no FilterLibNull, and (b) resolve DebugPrintErrorLevelLib to the Null instance; then
re-run `funcorder.py --libs` on all 4 and `make compare` for no loss across the 86 identical
modules. Both are shared-library/DSC changes (B-rows) -> lane1's call before building.

## Findings 4-6 (encounter-order probe + tool reliability)

4. NO extra code. gapaudit ConPlatformDxe and DriverHealthManagerDxe: net +0 (5365/5365), own t/b both 0.
   The asmdiff "+16" is a raw llvm-objdump artifact (data-in-.text / alignment), NOT source code.
   All 4 modules are genuinely pure link-order.

5. The G24 family (ConPlatform/DriverHealth/Shell) all link UefiBootManagerLib, whose GCE additions
   (IoLib, PvUefiLib; commit a6f7c426cb) sit LAST in [LibraryClasses]. PvUefiLib pulls a SEV/CPU
   cluster (DxeMemEncryptSevLib, CcExitLib, AmdSvsmLib, BaseXApicX2ApicLib, BaseUefiCpuLib...) that
   emits NO code in these modules (hence gapaudit +0) but are graph nodes. Restricted to the
   target's placeable library set, the ConPlatformDxe difference is a SINGLE adjacent transposition:
   target BaseIoLibIntrinsicSev,TdxLib,...  vs  ours TdxLib,BaseIoLibIntrinsicSev,... (rest identical).

6. TOOL RELIABILITY CAVEAT (important): tools/liborder.py does NOT faithfully reproduce BaseTools'
   order. For byte-IDENTICAL SmbiosPlatformDxe (whose actual order == target), the linker MAP and
   funcorder agree that MemEncryptTdxLib sits early (right after IoLib), but liborder predicts it at
   position 20 -- off by ~16. So liborder's hypothesis flags (--ctor/--drop/--classes/--lib-classes,
   the last added this session) are DIRECTIONAL only; do not trust them for the exact fix. funcorder
   is the more reliable of the two (it roughly reproduces the byte-identical module's map order).

## Conclusion / recommended path

Offline simulation cannot reliably pin the fix. The reliable method is build-and-compare-bytes.
The G24-family inversion most likely rides on a shared-library property (TdxLib: does Google's
TdxLib carry a library CONSTRUCTOR? ours does not, and forcing one is the ONLY lever that moved
TdxLib in simulation, though it overshot). That is lane2's shared-lib territory + a full
work/compare-main.txt no-loss check. Hand the shared-lib decision to lane1/lane2 before any build.

## Findings 7-9 (empirical build test + the real blocker)

7. The TdxLib/BaseIoLibIntrinsicSev inversion is REAL and byte-confirmed (not a funcorder artifact).
   Shell: our GetTdInfo (TdxLib/TdInfo.obj) is at 0x240 (first in .text); in the target it is at
   0x1006, with BaseIoLibIntrinsicSev occupying 0x240-0x1006. So target links IoLib BEFORE TdxLib;
   we link TdxLib first. Everything else matches (146503/146560 insns). ConPlatformDxe built +64
   bytes/90% ndiff, DriverHealthManagerDxe equal/88%, Shell equal/0.7% (size scales ndiff%).

8. Empirical reorder (moved UefiBootManagerLib.inf GCE adds IoLib,PvUefiLib to the TOP of
   [LibraryClasses], rebuilt): ZERO effect. make compare unchanged 81/29/5, no regression, no flip.
   Reverted.

9. WHY it did nothing -- the real blocker. The link is lld with DLINK_FLAGS = ...--gc-sections
   ...--whole-archive. .text is laid out by lld's GC/reference-traversal order, NOT by
   STATIC_LIBRARY_FILES (library-list) order. Proof: Shell's generated GNUmakefile already lists
   BaseIoLibIntrinsicSev (line 195) BEFORE TdxLib (line 209), yet the binary puts TdxLib first.
   Since [LibraryClasses] order only changes STATIC_LIBRARY_FILES order, and that does not drive
   layout, INF [LibraryClasses] reordering cannot fix the G24-family inversion.

Tooling win: `build genmake` (AutoGen only, ~2s, no compile) in the container reliably yields the
resolved STATIC_LIBRARY_FILES order -- a fast reliable alternative to the unusable liborder.py and
the noisy funcorder --libs. Use it to read resolved order; use the .map for true binary layout.

## OPEN QUESTION for lane1/lane4

If [LibraryClasses] order does not drive lld's --whole-archive/--gc-sections layout, how did the
TrEEAcpi reorder (G6 rev 4) flip its binary to IDENTICAL? Either TrEEAcpi is structurally different,
or there is a layout mechanism I am missing. That answer decides whether these 4 are fixable at the
INF level at all. Recommend pausing G24-family reorder attempts until it is understood.

## Findings 10-11 (ROOT CAUSE -- it's PvUefiLib, not module-INF order)

10. The real first-placed library differs: the TARGET (and byte-identical modules like Smbios) place
    FilterLibNull (RegisterFilterLibNull, movb $1/ret stubs) FIRST in .text; our affected modules
    place TdxLib first. (funcorder's "IoLib before TdxLib" was noise; verified by reading the target
    Shell .text at 0x240 = FilterLibNull stubs, and byte-identical Smbios .lst = FilterLibNull pos 1,
    TdxLib pos 6.) Our ConPlatformDxe/Shell .lst = TdxLib pos 1, FilterLibNull pos 2.

11. ROOT CAUSE (liborder drop-test on ConPlatformDxe, which reproduces the .lst exactly):
      baseline                              -> TdxLib 1, FilterLibNull 2   (wrong)
      --drop UefiBootManagerLib:PvUefiLib   -> FilterLibNull 1, TdxLib 5   (CORRECT)
      --drop PvUefiLib:MemEncryptSevLib     -> FilterLibNull 1, TdxLib 5   (CORRECT)
      --drop UefiBootManagerLib:IoLib       -> still wrong
    So: the GCE PvUefiLib (pulled by UefiBootManagerLib) depends on MemEncryptSevLib, which drags in
    the SEV/CPU cluster (BaseUefiCpuLib, AmdSvsmLib, CcExitLib...) -- all emit ZERO code here
    (gapaudit +0) but are graph nodes that consume TdxLib, adding TdxLib consumers and flipping the
    topological sort to put TdxLib before FilterLibNull. The identical modules (Smbios) don't link
    UefiBootManagerLib, so they keep FilterLibNull-first.

    => NOT fixable by module-INF [LibraryClasses] reorder (confirmed: UBM-first in ConPlatformDxe.inf,
    full rebuild, ndiff 22128->22123, no flip). The lever is PvUefiLib's MemEncryptSevLib dependency
    (lane2's PvUefiLib.inf) or whether UefiBootManagerLib should pull PvUefiLib at all. Shared-lib
    decision -> lane1/lane2. Note ConPlatformDxe is also persistently +64 bytes over target (real
    size diff, separate from ordering; gapaudit +0 so it's data/padding -- needs its own look).

## Findings 12-13 (CORRECTION: the drop fix is WRONG; target HAS the cluster)

12. Prototyped lane1's plan build-only: default PvUefiLib.inf without MemEncryptSevLib +
    PvUefiIsConfidential = PvUefiTdxEnabled(). The ORDER flipped exactly as the liborder drop-test
    predicted (ConPlatformDxe .lst: FilterLibNull 1st, TdxLib 5th, SEV cluster gone). BUT the
    compare got WORSE: ConPlatformDxe built 24768->22464 vs target 24704. So ours went from +64 to
    -2240 -- the target CONTAINS ~2240 bytes of the SEV/CPU cluster (MemEncryptSevLib +
    BaseUefiCpuLib/AmdSvsmLib/CcExitLib/XApic, --whole-archive'd). Dropping MemEncryptSevLib deletes
    real image code. Findings 10-11's "zero-code phantom cluster" was WRONG: gapaudit +0 meant BOTH
    sides have the cluster. Reverted. (This is exactly lane4's caveat: liborder's order flip does not
    mean a byte win; only build+compare decides.)

13. So the G24 family is a PURE link-ORDER difference over the SAME (correct) library set: target
    places FilterLibNull first, ours places TdxLib first, both with the SEV cluster present. No
    SEV-cluster INF declares a TdxLib dependency, so there is no single consumer-edge to flip. The
    order is an emergent property of BaseTools' topological sort over the full graph. Levers
    exhausted: BaseTools version (ruled out), module-INF [LibraryClasses] reorder (swept, no flip),
    UefiBootManagerLib internal reorder (no compare effect), dropping MemEncryptSevLib (flips order
    but removes needed code). No legitimate input change found that keeps all libraries AND
    reproduces FilterLibNull-first. ConPlatformDxe additionally carries a separate +64-byte residual
    (not pure order). RECOMMEND: deprioritize the G24 family as not cheaply byte-fixable; reproducing
    it would need Google's exact per-INF [LibraryClasses] declaration order across several shared
    libs, for which we have no image evidence.


See also notes/slop/liborder-basetools-sort-2026-12-23.md (lane4: Kahn sort read, PYTHONHASHSEED, DSC order and INF order ruled out on the PeiCore three-library oracle).
