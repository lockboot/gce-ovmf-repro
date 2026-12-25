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

## PROGRESS (byte chase, lane1 said go)

### Lever 1 (applied, verified, NO regression): UefiBootManagerLib IoLib order
libsearch over UefiBootManagerLib.inf [LibraryClasses] vs the target order: moving `IoLib` to
BEFORE `PvUefiLib` (was last) places DxeCcProbeLib at link slot #9 (right after
PlatformDebugLibIoPort) == target. Edit made in work/lane5 edk2 worktree:
  MdeModulePkg/Library/UefiBootManagerLib/UefiBootManagerLib.inf : `...VariablePolicyHelperLib /
  IoLib / PvUefiLib` (swapped IoLib and PvUefiLib).
Rebuilt + `make -s compare`: still {IDENTICAL:80, DIFF:30, REBASED:5} -- no loss. matched insns
6648->6679. NOT committed (UefiBootManagerLib is lane1's G24 INF; waiting on lane1).

### ConPlatformDxe now fully diagnosed
- 162/163 functions byte-exact. The ONLY differing function is ProcessLibraryConstructorList
  (AutoGen.c). All other code is in ConPlatformDxe.c -> exact.
- Constructor SET and ORDER now match target EXACTLY (same 11 ctors, same order, same ASSERT helper
  frequency 11/11/11/11/10). The CcProbe lever fixed the dispatch order.
- Remaining delta #1 (the real one): every `movl $line,%edx` (the __LINE__ for each ctor's
  ASSERT_EFI_ERROR) is +0x1d (+29 decimal) in the target. => Google's AutoGen.c has 29 MORE lines
  before ProcessLibraryConstructorList. This is lane1's "~28 lines". Source = extra
  [Pcd]/[Guids]/[Protocols] declarations in some lib in the graph; prime suspect PvUefiLib.inf
  (lane2's). costs: FixedAtBuild PCD 9 / dynamic 6 / GUID|protocol 1; 29 = some combo.
- Remaining delta #2 (secondary): target's ctor-list has 2 extra insns at top (`addq $0xc,%rbx; jmp`)
  and ours 16 extra at bottom (an extra dispatch + double epilogue). Looks like a loop-rolled vs
  unrolled AutoGen/BaseTools codegen form -- may be a BaseTools-version artifact, not an INF lever.
- Size: all 64 extra bytes are in .text (0x5a80 vs 0x5a40); .data/.reloc identical. == the 16 insns.

### Needs coordination
The 29-line AutoGen shift is in PvUefiLib.inf territory (lane2 owns) per lane1 rule 3. Reported to
lane1 + lane2.

## Consistency test (lane1's), RESULT: +29 is PvUefiLib's
assertlines.py target vs built, AutoGen.c assert line (the ProcessLibraryConstructorList ASSERT):
- ConPlatformDxe (links UefiBootManagerLib + PvUefiLib): target=620 built=591 -> +29
- DxeCore       (links PvUefiLib, NOT UefiBootManagerLib): target=565 built=536 -> +29  <-- SAME
- PvUefiPei     (PEI): +47  (= PvUefiLib's +29 plus ~18 = 2 FixedAtBuild of its own module)
DxeCore matching +29 without UefiBootManagerLib => the +29 is PvUefiLib's, not UefiBootManagerLib's.
Cross-check: the 80 IDENTICAL modules include DxeMemEncryptSevLib consumers that lack PvUefiLib
(Ip4Dxe/SmbiosDxe/QemuRamfbDxe) -> not MemEncryptSevLib either. It is specifically PvUefiLib.

Constraint on the 29 lines: ConPlatformDxe .data is byte-identical (0x3c0) across target/ours, so
the 29 lines are UNREFERENCED declarations (GLOBAL_REMOVE_IF_UNREFERENCED -> linker-stripped, no
.data trace, only the __LINE__ shift). PvUefiLib.c (lane2's reconstruction) references only the 2
SharedMem PCDs (already declared FixedAtBuild in our AutoGen). So the exact 29-line set is NOT
derivable from the current .c or the binary data; needs lane2's knowledge of what Google's fuller
PvUefiLib.c referenced, or deeper decode. Do NOT pad with arbitrary tokens (lane2's caution +
semantic-correctness priority). 29 = e.g. 3 FixedAtBuild PCD (27)+2 GUID, or combos.

## AutoGen +29 fix APPLIED + VERIFIED (PvUefiLib.inf), and the TdxLib/IoLib layout blocker

PvUefiLib.inf now declares a 29-line set (calibration set: 14 EFI_CERT_* GUIDs + ImageSecurityDatabase
+ gPvUefiVariableLock/RuntimeProtocolGuid + PcdPvUefiRequestBase/Size as [Pcd] dynamic = 6 each).
Chosen because these are UNIFORMLY ABSENT from the consumers, so the shift is a clean +29 everywhere
(lane2 rejects the CERT GUIDs semantically -- they're DxeImageVerificationLib's -- but lane2's preferred
"neutral padding" GUIDs gEfiGlobalVariable/HobList are present in SOME consumers -> non-uniform count.
Token choice is lane2's to finalize; count 29 is from the image). Result after rebuild:
- ConPlatformDxe AutoGen shift 29->0; ProcessLibraryConstructorList now EXACT; 163/163 funcs exact.
- DriverHealthManagerDxe: 180/180 exact, AutoGen 0. Shell: 1673/1673 exact, AutoGen 0.
- make compare still {80,30,5} -- NO IDENTICAL/REBASED loss. Request PCDs are [PcdsDynamicDefault]
  in OvmfPkgX64.dsc (lines 740-741), so dynamic (6 lines), [FixedPcd] fails (not FixedAtBuild in .dec).

BUT none flip yet -- a SEPARATE pre-existing blocker: the TdxLib-before-IoLib vs IoLib-before-TdxLib
link-order inversion controls .text LAYOUT. funcorder on Shell: all functions are in the SAME order
target vs built, but shifted by a CONSTANT +0xb3 (179 bytes) because our .text starts with TdxLib's
GetTdInfo/TdSharedPageMask + FilterLibNull stubs (0x240..0x354) BEFORE IoLib, while the target puts
IoLib first (IoWrite8 at target 0x2a1 vs built 0x354). ConPlatformDxe: same, +64 bytes. This is the
single link-order inversion from the very first analysis. libsearch over UefiBootManagerLib and over
BaseIoLibIntrinsicSev both stall at "1 inversion" -- no single-lib class reorder crosses it.
IoLib (BaseIoLibIntrinsicSev) lists TdxLib as a dep, so TdxLib sorts to the front of .text in ours.
Fixing it means a shared-lib (BaseIoLibIntrinsicSev/TdxLib) change -> lane1 decision. This, not the
AutoGen shift, is what blocks the G24 family from IDENTICAL now.

## COMMITTED
- G24 rev 3 (e55c650874 -> merged ebbc01e909): UefiBootManagerLib lists IoLib before PvUefiLib.
- G21 rev 5 (c6a5d29bd0, on lane5-repro, lane2-acked, awaiting lane1 merge): PvUefiLib.inf declares
  the image's +29 AutoGen lines (PcdPvUefiRequestBase/Size dynamic + 17 uniform-absent GUIDs). Makes
  ProcessLibraryConstructorList byte-exact in all PvUefiLib consumers; ConPlatformDxe 163/163,
  DriverHealthManagerDxe 180/180, Shell 1673/1673 funcs exact. compare 80/30/5, no loss. Honest INF
  comment (count from image, tokens ours for uniform absence). rev 4 is lane2's PvUefiLib.c pass.

## TdxLib/IoLib .text-layout inversion = the remaining flip-blocker (reported to lane1, parked pending decision)
Confirmed real: target Shell IoLib IoRead8 @0x250 (0x10 into .text) => IoLib laid out FIRST, TdxLib
after. Ours: TdxLib GetTdInfo @0x240 first, IoLib @0x303 => constant +0xb3 (179B) shift of all later
funcs (=TdxLib GetTdInfo+TdSharedPageMask+FilterLibNull stubs our linker puts before IoLib). Cause:
BaseIoLibIntrinsicSev consumes TdxLib (IoLib->TdxLib), so the topo sort forces TdxLib before IoLib.
Family-only edges tried (ConPlatformDxe+Shell), NONE cross it: --edge PvUefiLib:TdxLib (pos 1->7),
--edge UefiBootManagerLib:TdxLib (->8, adjacent), both (->8), TdxLib first-in-PvUefiLib-classes (->8).
IoLib@9 never passed. lane1 forbade touching the shared IoLib->TdxLib edge (Ip4Dxe/SmbiosDxe need
TdxLib-first and have it). So the target gets IoLib-first WITH the edge via a graph path the
simulator-with-our-INFs doesn't model, or a linker section-placement effect liborder doesn't capture.
Out of family-only levers. Recommended parking as "characterized" (byte-exactness < coverage); G24
family is one known inversion from IDENTICAL, every other function exact.

lane1's cheap last check (drop the shared IoLib->TdxLib edge, TdxLib via PvUefiLib instead):
- --drop BaseIoLibIntrinsicSev:TdxLib --edge PvUefiLib:TdxLib on ConPlatformDxe DOES give target order
  (IoLib pos 8, TdxLib pos 26 -> IoLib first). So that IS the shape of Google's graph.
- BUT the safety loop (drop over all 85 IDENTICAL/REBASED modules that link TdxLib) shows it's NOT
  viable: 81/85 LOSE TdxLib entirely (IoLib is their only TdxLib consumer; IoLibInternalTdx calls
  TdVmCall -> those would fail to link), 4 reorder (Ip4Dxe/QemuKernelLoaderFsDxe/QemuRamfbDxe/
  SmbiosPlatformDxe, which keep TdxLib via DxeMemEncryptSevLib). 0 unchanged.
lane1's whole-tree supplier loop (drop IoLib->TdxLib, route TdxLib via a near-universal lib instead),
over all 85 identical/rebased + G24 family: NO single supplier both keeps the 85 identical modules
unchanged AND flips the family to IoLib-before-TdxLib.
- DxeCcProbeLib(+SecPei): flips family (IoLib before TdxLib) but REORDERS 80/85 identical (CcProbe is
  itself reached via IoLib->CcProbe, so routing TdxLib through it shifts TdxLib everywhere).
- BaseLib: 82/85 broken, family not flipped.
- PlatformDebugLibIoPort: only 9/85 broken (nearly preserves identical order!) but family NOT flipped.
- PlatformRomDebugLibIoPort / PeiServicesTablePointerLibIdt: 85/85 broken.
Root tension: a supplier late enough to flip the family also moves TdxLib for the identical modules;
the one that preserves them isn't late enough to flip. No per-family-safe whole-tree lever exists.

=> Dropping the shared edge destroys the baseline. Not viable. G24 family PARKED as "one TdxLib/IoLib
   .text layout inversion from IDENTICAL; every function byte-exact". Google's build must lack the
   global IoLib->TdxLib edge AND give every module an alternate TdxLib source -- a whole-tree graph
   difference we can't replicate per-family without breaking the 80 identical modules.

## PeiCore (G25) next (if lane1 doesn't redirect to TdxLib)
Two halves: (1) Image.c own-source +3 before line 284, +25 between 516-825 (assertlines confirmed
+3/+28), reconstructable as "(placeholder, ours)" code-free lines, commit as G25 rev 1 (lane1 OK'd);
(2) AutoGen +155 from a GCE PEI library graph (PeiCore currently links only BaseLib+DebugLib, 1 ctor;
target has AcpiTimer/PciCf8 etc.). PvUefiLib boot instance does NOT list PEI_CORE -> check the
PEI_CORE library-class mappings in the DSC (lane1's steer). target 1856B bigger => real extra code,
not just unreferenced decls (unlike G24).

## Bottom line
Every one of these modules' OWN CODE matches; the DIFF is purely (a) DxeCcProbeLib constructor
ordering + (b) AutoGen line count. That is BYTE-EXACTNESS, which the charter ranks below coverage.
Fixing (a) means changing a shared lib's constructor behaviour/INF (DxeCcProbeLib / BaseIoLibIntrinsicSev)
-> requires lane1 sign-off AND risks the 80 IDENTICAL modules. Recommend: characterize + park as
"not byte-reproduced" (like TdxDxe G16) unless byte-exactness is now the priority.

## FRESH LOOK (2026-12-23, lane1's 3 new angles) -> stays PARKED for good
lane1 asked: is TdxLib-before-IoLib a link-order effect or section placement (.data/.text split)?
Tested with the new clues (lane4 LTO+GenFw STATIC helpers; lane2 uniform +8192 B .data).

ANSWER: link/function-ORDER effect, NOT section placement. Evidence (ConPlatformDxe, 163/163 fns
byte-exact, DIFF by layout):
- funcorder --libs: target block order BaseIoLibIntrinsicSev -> TdxLib; ours TdxLib -> FilterLibNull
  -> BaseIoLibIntrinsicSev. Both blocks in .text.
- ConPlatformDxe .data byte-identical (0x3c0) target vs ours => no .data/.text split. lane2's +8192 B
  .data does NOT apply to the G24-inversion modules (it's a separate PvUefiLib-code-consumer thing;
  these modules link PvUefiLib for declarations only).
- Our DEBUG_CLANGDWARF_X64 is NON-LTO (tools_def.template:2938-2939 DEBUG flags lack -flto; the map
  shows per-object .text.<Func> sections + per-obj .debug_*). So .text order = lld section/object
  order = EDK2 topo sort, which puts TdxLib first as BaseIoLibIntrinsicSev's dependency.
- lane4's full-LTO angle is REFUTED as a global cause: a global LTO reorder we lacked would misorder
  EVERY module, but 33 are byte-IDENTICAL. So GCE's ordering == ours (non-LTO link order) for most
  modules; the inversion is specific to the BaseIoLibIntrinsicSev/TdxLib graph in the G24 family.
No per-module INF/source lever flips IoLib before TdxLib without reordering the IDENTICAL modules
(exhausted in the earlier analysis; lane1 forbade touching the shared IoLib->TdxLib edge). PARKED for
good. Moving to SecMain.
