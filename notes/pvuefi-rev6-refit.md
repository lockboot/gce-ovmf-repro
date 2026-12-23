# PvUefiLib rev-6 PortIOCall@389 re-fit — 4-move reorder map

Status: PLANNED, deferred to a fresh focused run (per lane1). Baseline: PvUefiLib.c at G85 tip
(8cc4b2c783). Goal: land the __LINE__ anchors below Read@167 by relocating the
`#ifdef PVUEFI_INSTANCE_CRYPT` block (3 moves) + shedding explanatory comments. Authoritative
anchor list: tools/pvuefi-recon.md SOURCE-LINE MAP.

## Current def lines (PvUefiLib.c @ G85) vs target anchors
| function                | current def line | target (DEBUG/ASSERT __LINE__) |
|-------------------------|------------------|--------------------------------|
| PvUefiPortIOCall        | 425 (DEBUG 434)  | DEBUG 389; ASSERT 392, 423, 425 |
| PvUefiCall              | 486              | ASSERT 503, 504, 524; DEBUG 539, 549 |
| PvUefiInitRequest       | 532              | DEBUG 812, 838                 |
| PvUefiGetFirmwareInfo   | 827              | ASSERT 1414, 1418              |
| MakePagesShared         | 879 (#ifdef crypto) | status-check ASSERT 488 (between PortIOCall & Call) |
| MakePagesPrivate        | 903 (#ifdef crypto) | (moves with MakePagesShared)  |
| AllocateSharedPages     | 927 (#ifdef crypto) | shared-page-alloc ASSERT 629, 646, 651 (between Call & InitRequest) |

Also fixed in the map: variable fns (Get/Set/Next/Query/RegisterLocked/SetMode) sit between
InitRequest (838) and Pkcs7GetSigners (1259); `<ASSERT(FALSE)>` 1213; Pkcs7GetSigners 1259/1260.

## Moves (top-down; one commit per landed anchor)
1. Shed ~45 explanatory-comment/blank lines in the Read(167) -> PortIOCall region. Charter rule:
   remove explanatory comments (they are the non-image padding and shift __LINE__); keep only
   image-proven padding. Result: PortIOCall DEBUG 434 -> 389. PortIOCall's internal ASSERT spacing
   (392/423/425 = DEBUG +3/+34/+36) is already correct from rev6b, so landing the DEBUG lands all.
   NOTE: this also shifts Call/InitRequest/etc up 45 (they are re-placed by moves 2-4).
   CHECKPOINT: PortIOCall byte-exact (variants.py / fnmatch); full no-loss compare.
2. Move MakePagesShared + MakePagesPrivate (the #ifdef crypto status-check, ASSERT 488) to BETWEEN
   PortIOCall and Call. Their physical lines push Call to 503-549 (dead in the default instance ->
   Call/PortIOCall adjacent in .text; the ASSERT 488 body appears in the crypto instance, e.g.
   SecurityStubDxe). CHECKPOINT: PvUefiCall byte-exact (503/504/524/539/549).
3. Move AllocateSharedPages + Copy*/Free* (crypto) to BETWEEN Call and InitRequest (ASSERT
   629/646/651). Pushes InitRequest to 812-838. CHECKPOINT: InitRequest byte-exact.
4. Move PvUefiGetFirmwareInfo (827) to the END (target 1414). CHECKPOINT: GetFirmwareInfo byte-exact.

Verify BOTH instances each block: PvUefiPei (default, crypto #ifdef'd out) and a crypto consumer
(SecurityStubDxe, -DPVUEFI_INSTANCE_CRYPT). The crypto-block relocation is behaviour-neutral.

## MOVE-1 DONE (623ecd2df6, G21 rev 6 re-fit 1/4, based on c65116b47c tip)
Shed 30 explanatory comment lines + 15 blank lines between Read(167) and PortIOCall. PortIOCall now
DEBUG 389 / ASSERT 392/423/425 (0x185/0x188/0x1a7/0x1a9) -- MATCHES target PvUefiPei AND SecurityStubDxe.
Write@143/Read@167 intact. No-loss held (compare 77/33/5; floor = 83 modules in
scratchpad/noloss-floor.txt). Measurement method: `python3 tools/gapaudit.py <Module>` regenerates
out/gapaudit/<Module>.{tgt,built}.s; grep `movl $0xNNN,%r9d` for DEBUG __LINE__ and `...,%edx` for
ASSERT __LINE__. NB: plain llvm-objdump on the .efi shows 0 callq (TE format) -- use the gapaudit .s.

## CRITICAL for MOVE 2 -- PvUefiCall needs INTERNAL RESTRUCTURE, not just repositioning
Measured target vs built SecurityStubDxe PvUefiCall anchors (address order = control flow):
  TARGET:  DEBUG 539(gate), ASSERT 503(SharedPA), ASSERT 504(sizeof), DEBUG 549(reqPA), ASSERT 524(SharedVA)
  BUILT:   DEBUG 449(gate), ASSERT 459(SharedPA), ASSERT 460(sizeof), DEBUG 469(reqPA), ASSERT 479(SharedVA)
Same address-order SEQUENCE (D,A,A,D,A) => instruction/block order already matches; ONLY the source
__LINE__ numbers differ. But target line numbers are NON-MONOTONIC with address: the gate DEBUG is at
line 539 while the SharedPA/sizeof asserts are at 503/504 (36/35 lines ABOVE it) and SharedVA at 524.
So the image's SOURCE writes the shared-PA else-block (asserts 503/504, SharedVA 524) PHYSICALLY ABOVE
the confidential gate (DEBUG 539) and the reqPA DEBUG (549). Our source has the gate FIRST (monotonic).
To byte-match, restructure PvUefiCall to "gate-second-in-source" (behaviour identical because
PvUefiRequestInPlace() already folds in GoneVirtual):
  decls; if (RequestInPlace) RequestPaPtr=&mRequestPa;
  else { if(SharedPA==0){PcdGet64; ASSERT!=0 @503; ASSERT sizeof @504; SharedVA=..} ASSERT SharedVA @524; CopyMem->shared; RequestPaPtr=&mRequestSharedPA; }
  if (IsConfidential() && GoneVirtual()) { DEBUG @539; PvUefiPortIOCall(); return; }
  RequestPa=*ptr; DEBUG reqPA @549; Write(0,RequestPa); poll; if(RequestInPlace)return; CopyMem back;
Target shared-page-alloc (AllocateSharedPages, Move 3) address-order anchors: ASSERT 646(!GoneVirtual),
651(Pages!=NULL), then DEBUG 469/478, ASSERT 488(status-check), DEBUG 610/619, ASSERT 629. Decode the
exact internal line map from out/gapaudit/SecurityStubDxe.tgt.s before Move 3 (it is NOT the current
source order either). 488 = ASSERT_EFI_ERROR inside MakePagesShared's caller path / AllocateSharedPages.
NOTE: RE-FIT IS PAUSED at Move 1 (lane1 prioritized the PvUefiQueryFallbackEmulation functional item).

## MOVE-2 FINDINGS (2026-12-23) -- gate-second hypothesis DISPROVEN; PvUefiCall is a hard nuance
Fully decoded target SecurityStubDxe. Corrections to the plan above:
- The 4 "moves" are COUPLED, not independent: every function from PortIOCall to GetFirmwareInfo shifts
  together, and SecurityStubDxe only byte-exacts when the WHOLE middle layout lands at once. Committing
  one function's anchors in isolation shifts all the others off. So this is one big coupled layout pass,
  not 4 separately-verifiable commits.
- Functions need CODE ADDED vs our reconstruction (decoded from the image):
  * MakePagesShared: add ASSERT_EFI_ERROR(Status) before return  -> lands ASSERT 488. DEBUG SEV 469, TDX 478.
    Target has ~9 src lines SEV-DEBUG..TDX-DEBUG and ~10 TDX-DEBUG..ASSERT (we have 5/4) -> pad or multi-line.
  * MakePagesPrivate: add ASSERT_EFI_ERROR(Status) -> ASSERT 629. DEBUG SEV 610, TDX 619.
  * AllocateSharedPages: add ASSERT(!PvUefiGoneVirtual()) at the TOP -> 646; ASSERT(Buffer!=NULL) -> 651;
    it INLINES MakePagesShared (clang), so MakePagesShared's 469/478/488 re-appear inside it in .text.
  * AllocateSharedPages RETURNS the Buffer (VOID*), MakePagesShared called then its Status asserted inside.
- PvUefiCall HARD NUANCE (do NOT grind, per user): target codegen is GATE-FIRST (entry calls
  IsConfidential@0x7582 then GoneVirtual@0x75c2, DEBUG 539, tailcall PvUefiPortIOCall; 0x75a2=RequestInPlace
  checked only on the not-gate path). BUT its source __LINE__ are non-monotonic for gate-first:
  gate DEBUG 539 sits ABOVE asserts 503/504/524 in line number yet the gate is the lexically-first stmt.
  No plain gate-first source yields that. GATE-SECOND source (asserts before gate) was my earlier idea but
  it is WRONG: it adds an extra PvUefiRequestInPlace() call before the gate in the gate-true path (ours is
  noinline, cannot CSE), so codegen gains a call -> does NOT match the target's gate-true path. So neither
  gate-first nor gate-second plain source reproduces the target's (instrs, __LINE__) pair. This is an
  LLVM block-placement / source-layout nuance. Flagged to lane1; awaiting decision (accept PvUefiCall as
  semantic-equiv-not-byte-exact, or pair-decode the original source structure).
- Large comment-gaps are real: Call(549)->InitRequest(812) ~ 260 src lines for ~5 small helpers;
  the image had extensive (stripped) comments there. Padding with code-free lines is the charter method,
  but ~20-150 consecutive blank lines hurts the "readable source" goal -- confirm padding style with lane1
  (bare blanks vs labelled "(placeholder, ours)" vs restoring docs and accepting they are ours).

## Key facts / gotchas (carried from this session)
- PERF (G84 1da43a1a67 / G85 8cc4b2c783, both merged): ONLY the two getters (GetVariable,
  GetNextVariableName) have PERF_FUNCTION_BEGIN/END, wrapped `if (!PvUefiGoneVirtual()) {...}`;
  single PERF_FUNCTION_END at a single exit. Set/Query/RegisterLocked/SetMode do NOT.
  PERF_FUNCTION_START_ID 0x30, END_ID 0x31; gate LogPerformanceMeasurementEnabled(PERF_GENERAL_TYPE
  0x40). #include <Library/PerformanceLib.h> + PerformanceLib in the INF; resolves to
  BasePerformanceLibNull (no DSC/Pcd change needed, non-LTO -> the gate+body calls stay real).
  Getters: GetVariable 0.826, GetNextVariableName 0.769.
- Wrap predicate (A): phase-split gone-virtual (DXE reads a flag `movb 0x90b2(%rip)`; PEI is a
  constant-FALSE stub `xorl eax; retq`) = the image's EfiGoneVirtual (UefiRuntimeLib DXE + PEI
  stub). Decision (i): keep PvUefiGoneVirtual. DXE getters already match (it is out-of-line there,
  movb flag). PvUefiPei getters keep a +0.025 residual (PvUefiGoneVirtual inlines in PEI -> cmpb,
  vs image's out-of-line callq). Closing it would need a PEI EfiGoneVirtual/AtRuntime stub lib
  (cross-phase plumbing + AutoGen) for PEI-only gain -> not worth it now. lane1 flagged the
  UefiRuntimeLib dependency as relevant to lane5's AutoGen placeholder re-derivation.
- 504 sizeof ASSERT DOES exist (imm 0x1F8 in PvUefiPei/SecurityStubDxe/PvUefiRuntimeDxe); recon
  line 232's "no 504, drop it" was WRONG (corrected). Keep all three Call ASSERTs 503/504/524.
- No LTO in CLANGDWARF: out-of-line library calls (Null Performance/MemEncrypt) stay as real calls,
  matching the image modulo relocation.
- CRLF file; the Edit tool preserves CRLF. Adding an #include shifts anchors +1 -> compensate by
  removing one blank to keep Write@143/Read@167 (G84 did exactly this).
- G49 struct trick: mRequest is the middle member of a struct { GuardBefore[SIZE_4KB]; Request;
  GuardAfter[SIZE_4KB]; } mRequestBlock + `#define mRequest (mRequestBlock.Request)`, so the 4 KiB
  guards survive -gc-sections. Do not disturb when reordering.
- Charter: NO explanatory comments in reconstruction source (they shift __LINE__); explanations go
  in commit messages / PATCHES.md; code-free lines only as image-proven "(placeholder, ours)".

## Tooling
- variants.py (copied to work/build/tools/): `capture PvUefiPei <Fn> --target-range S-E`, then
  `run PvUefiPei <Fn> <dir>`. Always pass --target-range (fnbyname auto-estimate is unreliable).
- gapaudit.py / autogenshift.py (copied to work/build/tools/): run from work/build so they read
  this workspace's out/.
- no-loss baseline: ../compare-main.txt (81/29/5); the only expected DIFFs are the 4 pre-existing
  non-PvUefiLib rebase regressions (httpDynamicCommand, LinuxInitrdDynamicShellCommand, LogoDxe,
  tftpDynamicCommand).

lane4 note for lane2 (rev 6 follow-up): in Tcg2Dxe the target's PvUefiStreamOut copies the buffer with SIMD movdqu/XMM where ours is scalar (+39); check the streamer's copy loop shape after the re-fit.
