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

## DIAGNOSIS (2026-12-23): uniform 0.885 on InternalSetPageState = missing SNP cache-coherency mitigation
lane1 was right: a missing upstream follow-up. Our BaseMemEncryptSevLib lacks the upstream SEV-SNP
cache-line-eviction coherency mitigation (edk2 ~2024, "2021-2024" header). Confirmed the TARGET has it:
target InternalSetPageState has shlq $0xc (GFN<<12) at 0xfffcf99e + cmpl $0x1,%ebp (PageSize==2MB) +
a cached flag read at 0x80b000 -- i.e. the gated SevEvictCache loop.

Upstream additions (fetched to scratchpad/upstream/):
- SnpPageStateChangeInternal.c (MINE): `#define PAGES_PER_2MB_ENTRY 512`; STATIC SevEvictCache(Address,
  NumPages) that reads the first+last byte of each 4K page (SEV cache-line flush trick); and in
  InternalSetPageState's SevSnpPagePrivate branch, after AmdSvsmSnpPvalidate(Info):
    if (MemEncryptSevSnpDoCoherencyMitigation ()) {
      for (Index = 0; Index <= Info->Header.EndEntry; Index++) {
        Address     = LShiftU64 ((UINT64)Info->Entry[Index].GuestFrameNumber, EFI_PAGE_SHIFT);
        RmpPageSize = Info->Entry[Index].PageSize;
        SevEvictCache (Address, RmpPageSize == PvalidatePageSize2MB ? PAGES_PER_2MB_ENTRY : 1);
      }
    }
  (new locals Index, Address, RmpPageSize).
- {Sec,Pei,Dxe}MemEncryptSevLibInternal.c (LANE4's files): MemEncryptSevSnpDoCoherencyMitigation(VOID):
    SevEsWorkArea = GetSevEsWorkArea(); if (NULL) return FALSE;
    return MemEncryptSevSnpIsEnabled() && ((SevEsWorkArea->Flags & SEV_ES_WORK_AREA_FLAG_CSFW_NO)==0);
- MemEncryptSevLib.h (shared): + BOOLEAN EFIAPI MemEncryptSevSnpDoCoherencyMitigation(VOID); decl.
- WorkArea.h (shared): + SEV_ES_WORK_AREA_FLAG_CSFW_NO define (+ a Flags field in SEC_SEV_ES_WORK_AREA
  if not already present). GetSevEsWorkArea already exists in our tree; the flag + fn do not.
- (Separate, maybe the SecMain reset path): the SEC code that SETS the CSFW_NO work-area flag from a
  feature check -- a later commit; needed for runtime, and possibly for SEC reset-path byte-identity.

COORDINATION: spans lane4's 3 Internal files (lane4 is editing DxeMemEncryptSevLibInternal.c now for
MemEncryptSevGetEncryptionMask -> concurrent-edit conflict risk) + shared headers. Reported to lane1,
pinged lane4. My part (SnpPageStateChangeInternal.c) is ready to write but won't compile until the
DoCoherencyMitigation defs + header decl land, so coordinating the split before editing.

## CHERRY-PICK ATTEMPT (2026-12-23): order reversed + U38 needs adaptation
- APPLY ORDER: 3b0d834db2 ("Evict cache lines", adds SevEvictCache + PAGES_PER_2MB_ENTRY + the
  UNCONDITIONAL loop) is the ANCESTOR of 20f24c0f67 ("Check if needed", wraps the loop in
  if(MemEncryptSevSnpDoCoherencyMitigation)). So apply 3b0d834db2 FIRST, then 20f24c0f67. (lane1's
  U38/U39 apply-order was reversed; git ancestry is authoritative. Author-dates mislead: 20f24c0f67
  is dated Jul, 3b0d834db2 Aug, but 3b0d is the ancestor.)
- 3b0d834db2 cherry-picks cleanly: one trivial conflict (keep BOTH our GCE IS_ALIGNED define AND the
  new PAGES_PER_2MB_ENTRY). Adds SevEvictCache + unconditional loop.
- 20f24c0f67 is NOT a clean -x; depends on 196e496a4e (NOT taking) + an MdePkg bit:
  (1) ReceivedVc->Flags work-area rename + SEV_ES_WORK_AREA_FLAG_VC/CSFW_NO (needed for SEC/PEI
      DoCoherencyMitigation which reads SevEsWorkArea->Flags & CSFW_NO). Small blast radius:
      WorkArea.h field + ResetVector.nasmb define + AmdSev.asm lines 330/426.
  (2) MemEncryptSevEsDebugVirtualizationIsEnabled (196e496a4e's) -- SKIP, unrelated.
  (3) MdePkg CPUID_MEMORY_ENCRYPTION_INFO_EBX.Bits.CoherencySfwNo (Fn8000001F_EBX[31]) -- NOT in our
      MdePkg struct. DXE DoCoherencyMitigation = SevSnpEnabled && !MemEncryptCoherencSfwNo() where
      MemEncryptCoherencSfwNo reads that CPUID bit. Avoid the shared MdePkg change by using
      (RegEbx.Uint32 & BIT31) instead of .Bits.CoherencySfwNo (library-local).
  (4) RESET-VECTOR RISK (lane1): AmdSev.asm adds `bt ebx,31; jnc; or byte[FLAGS],CSFW_NO` -- sets the
      flag from CPUID. Reset vector is byte-identical today; build+check, and if it regresses drop
      this asm hunk (flag never set -> DoCoherencyMitigation returns SevSnpEnabled, mitigation
      always-on for SNP, fine) and record where the flag is/isn't set.
- DXE path is self-contained (CPUID), independent of the reset vector. SEC/PEI read the flag.
- lane1's note confirmed: MemEncryptSevGetEncryptionMask +11 is U38's Dxe hunk (2 new statics at top
  shift __LINE__) -> applying U38 faithfully should also fix that.
- Reset to clean (tip 201c32c460); asked lane1 to confirm the adaptation method before executing.

## EMPIRICAL RESULT (2026-12-23): U38/U39/U40 backport OVERSHOOTS, worsens InternalSetPageState -> reverted
Applied 3b0d834db2 (U38 evict) + 07ba06fdf7 (U39 MdePkg CoherencySfwNo bit) + 20f24c0f67 (U40 adapted:
Flags rename, skip DebugVirtualizationIsEnabled/196e496a4e, reset-vector hunk DROPPED since the reset
vector is byte-identical today = image lacks it -> CSFW_NO flag never set -> DoCoherencyMitigation
returns SevSnpEnabled, mitigation always-on for SNP). Built clean, CRLF OK.

Result (full compare + gapaudit, all verified):
- NO module-IDENTITY regression: compare held 82/6/29; no IDENTICAL/REBASED lost.
- SecMain 274/282 -> 275/283 exact (+1: the target evidently HAS SevEvictCache/DoCoherencyMitigation
  as a standalone function that now matches).
- BUT the ASSIGNED function got WORSE: InternalSetPageState 0.885 (205 insns) -> 0.550 (238 insns).
  Target InternalSetPageState is ~202-213 insns (≈ our ORIGINAL 205). Our U38+U39 version is 238 with
  3 extra callee-saved pushes (rbp/r15/r14) and shifted regalloc = the SevEvictCache loop + the
  DoCoherencyMitigation gating that the TARGET's InternalSetPageState does NOT contain.
- Modules OVERSHOOT: SecMain net +12 -> -30; IoMmuDxe +44 -> -41 (now more insns than target).

INTERPRETATION: the uniform 0.885 on InternalSetPageState is NOT "missing coherency mitigation in the
U38/U39 InternalSetPageState form". The target's InternalSetPageState is ~our original length, so the
0.885 is ~24 DIFFERING insns (same length), not a missing block. The target may have SevEvictCache as
a standalone function (the +1 exact) but does NOT gate/structure InternalSetPageState the way U38/U39
do. Applying them adds code the image lacks -> overshoot. Reverted to clean (tip c35e55ce0d).
Reported to lane1: the "apply U38/U39 to close the 0.885" plan is disconfirmed for InternalSetPageState.

## REAL CAUSE FOUND (2026-12-23): uniform 0.885 = a 1-line comment __LINE__ shift, NOT coherency
Decoded the target InternalSetPageState: after stripping fnbyname's 8-insn leading artifact, the ONLY
real diff was ONE immediate -- an inlined DebugAssert LineNumber: push $0x29 (ours, line 41) vs push
$0x28 (target, line 40). The assert is MemoryStateToGhcbOp's `default: ASSERT (0);` in
SnpPageStateChangeInternal.c (FileName string "SnpPageStateChangeInternal.c", Description "0").

Cause: lane2's U60-U63 added a 1-line explanatory comment at line 25 ("// GCE: this tree lacks the
header IS_ALIGNED; the page-state loop needs it.") above the IS_ALIGNED #define. That comment shifts
EVERY __LINE__ in the file by +1, so MemoryStateToGhcbOp's ASSERT (and every other inlined assert in
the file) is one line high. GCE's real file has the define WITHOUT our explanatory comment.

FIX (verified, in worktree, uncommitted): remove the 1 comment line (keep the #define). ASSERT ->
line 40. Result: SecMain 275/282 -> 277/282 exact (InternalSetPageState 0.885->EXACT AND
SnpPageStateFailureTerminate 0.833->EXACT, both in this file). No-loss 82/6/29, zero regression.
Shared lib -> fixes these two functions byte-exact in ALL SEV-SNP consumers (SecMain, AmdSevDxe,
IoMmuDxe, FvbServicesRuntimeDxe, SecurityStubDxe, BootScriptExecutorDxe, TpmMmioSevDecryptPei, MP).

So U38/U39/U40 (coherency) were a red herring for the 0.885 and were correctly reverted (they
overshoot). The remaining per-module SEV diffs (MemEncryptSevGetEncryptionMask +11,
MemEncryptSevSnpPreValidateSystemRam +12) are SEPARATE (likely the AutoGen-18 story / another cause).
This fix corrects lane2's U60-U63 -> reported to lane1 for the ledger ID before committing.

## SevEvictCache RE-CHECK (2026-12-23, lane1's request): image does NOT carry it. CORRECTION.
Searched target SecMain and AmdSevDxe for the SevEvictCache signature (a loop reading the first and
last byte of each 4K page: a byte read at +0xfff/SIZE_4KB-1, with a shl $0xc page-index loop). ZERO
+0xfff byte reads in either target. The only `shl $0xc` in target SecMain (fffcf99e) is the normal
GuestFrameNumber<<12 address conversion in the page-state path, not an eviction loop.

CONCLUSION: the image does NOT carry the SEV-SNP cache-coherency mitigation (no SevEvictCache, and
InternalSetPageState matches byte-exact with NO eviction loop). My earlier "+1 exact" when applying
U38/U39 was a coincidental alignment of some other function (likely a __LINE__/MdePkg-bit side effect),
NOT SevEvictCache matching. Do not record the coherency mitigation as present. U38/U39/U40 stay
reverted/dropped. The real InternalSetPageState fix was the U60 rev 2 comment removal (committed).
