# lane5: SecMain triage (2026-12-23)

SecMain: 274/282 functions exact, SAME size (81216/81216), DIFF (ndiff 58581, first 0xa8 hdr — i.e.
the diffs are scattered small codegen deltas in 8 functions, not a size/layout shift). Tip 1ef189f6f1.

The 8 non-exact functions split into SecMain-own vs shared-lib:

SecMain-OWN (mine, but both hard/low-yield):
- SecMapApicBaseUnencrypted (0.615, AmdSev.c:333): the source ALREADY uses Entry=&PageTable[Index]
  (pointer), but under -Oz our clang folds the pointer back into the direct addressing mode
  (mov %rcx,0x810000(,%rdx,8)) on each store, whereas the target hoists &PageTable[Index] into a
  register (lea ...,%r8; mov %rcx,(%r8)) and reuses it. Pure register-allocation/addressing choice,
  not a source-shape fix. Hard to force from source; -Oz codegen match.
- ProcessLibraryConstructorList (0.859, AutoGen): AutoGen __LINE__ shift (fnbyname diff is a garbled
  range-overshoot artifact). Same class as PeiCore's +8 -> almost certainly unrecoverable unreferenced
  declarations. Not forcible without inventing.

SHARED-LIB (cross-cutting; NOT SecMain-specific; fixing these helps AmdSevDxe + other SEV modules too):
- BaseMemEncryptSevLib SEV-SNP page-state: InternalSetPageState (SnpPageStateChange.h),
  MemEncryptSevSnpPreValidateSystemRam (X64/DxeSnpSystemRamValidate.c), SnpPageStateFailureTerminate
  (X64/SecSnpSystemRamValidate.c). These are the same SEV-SNP Pvalidate/page-state code that is the
  0x756 "BasePvalidate" gap in AmdSevDxe (G70 notes). A shared reconstruction.
- CcExitLib #VE/#VC: CcExitHandleVe (CcExitVeHandler.c), VmgExitIssueAssert (PeiDxeCcExitVcHandler.c).
  CcExitLib is lane2's area (U51). Shared.
- SevEsProtocolFailure (AmdSev.h inline), small.

ASSESSMENT: no quick SecMain-own win (the 2 own functions are a -Oz codegen-allocation diff + an
unrecoverable AutoGen __LINE__). The meaningful SecMain gains are a shared BaseMemEncryptSevLib
SEV-SNP page-state reconstruction (would also close AmdSevDxe's 0x756 gap) and CcExitLib (lane2).
All SEV-only (lowest trust priority). Reported to lane1 for scoping.
