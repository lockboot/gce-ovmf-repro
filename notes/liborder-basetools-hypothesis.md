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

## Finding 3 (the real lever): target lacks two libraries our build links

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
