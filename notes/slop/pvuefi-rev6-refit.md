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
  in commit messages / notes/PATCHES.md; code-free lines only as image-proven "(placeholder, ours)".

## Tooling
- variants.py (copied to work/build/tools/): `capture PvUefiPei <Fn> --target-range S-E`, then
  `run PvUefiPei <Fn> <dir>`. Always pass --target-range (fnbyname auto-estimate is unreliable).
- gapaudit.py / autogenshift.py (copied to work/build/tools/): run from work/build so they read
  this workspace's out/.
- no-loss baseline: ../compare-main.txt (81/29/5); the only expected DIFFs are the 4 pre-existing
  non-PvUefiLib rebase regressions (httpDynamicCommand, LinuxInitrdDynamicShellCommand, LogoDxe,
  tftpDynamicCommand).

lane4 note for lane2 (rev 6 follow-up): in Tcg2Dxe the target's PvUefiStreamOut copies the buffer with SIMD movdqu/XMM where ours is scalar (+39); check the streamer's copy loop shape after the re-fit.

## STAGE 1 DONE (uncommitted->committing) -- PortIOCall..Call section, anchors 1-8
Validated lane1's helper hypothesis: extracted PvUefiPlaceRequest() (asserts 503/504) and
PvUefiRetrieveRequest() (assert 524) as STATIC helpers ABOVE PvUefiCall; clang inlines them, giving
gate-first codegen with non-monotonic __LINE__ exactly like the image (verified masked-diff: only the
pre-existing GoneVirtual inline/out-of-line residual differs). Moved MakePagesShared up between PortIOCall
and the helpers (#ifdef crypto), added ASSERT_EFI_ERROR -> 488, multi-line MemEncrypt calls for spacing.
Landed anchors (verified in SecurityStubDxe, line values match target in address order):
  MakePagesShared SEV 469, TDX 478, ASSERT_EFI_ERROR 488 (inlined into AllocateSharedPages)
  PlaceRequest ASSERT 503/504 ; RetrieveRequest ASSERT 524 ; PvUefiCall gate DEBUG 539, reqPA 549
SecurityStubDxe net +132 -> +112. Baseline IDENTICAL, no-loss 77/33/5 (floor 83 held). Build fast.
Padding method that worked: 1 "(placeholder, ours)" marker + blank lines in the #ifdef gap; multi-line
calls + blank runs between anchors. To shift all anchors +N, add N lines above the first anchor.

## REMAINING (Stage 2 + 3), source order per target:
Stage 2 (Call..InitRequest): MOVE the crypto shared-page helpers (currently after GetFirmwareInfo) to
BETWEEN PvUefiCall and InitRequest, #ifdef crypto:
  MakePagesPrivate: DEBUG SEV 610, TDX 619, add ASSERT_EFI_ERROR 629.
  AllocateSharedPages: add ASSERT(!PvUefiGoneVirtual()) 646 at TOP; DEBUG(Pages, no __LINE__); AllocatePages;
    ASSERT(Buffer!=NULL) 651; then MakePagesShared(Buffer,Pages) [inlined]; return Buffer.
  AllocateAndCopyToSharedPages, CopyFromSharedPages, FreeSharedPages (no __LINE__ anchors).
  then padding to InitRequest DEBUG 812, RequestSize DEBUG 838.
Stage 3 (InitRequest..end): variables (PERF getters already done), then #ifdef crypto VERIFY functions
  Authenticode / Pkcs7 (ASSERT(FALSE) 1213, ASSERT 1259/1260) / X509, then GetFirmwareInfo at the END
  (ASSERT 1414/1418). Big comment-gaps -> labelled placeholder padding (lane1 OK'd 100+ lines).
After the coupled commit: revisit the GoneVirtual out-of-line predicate (deferred (i), now blocks
PvUefiCall byte-exactness in SecurityStubDxe) -- phase-split FALSE(PEI)/flag(DXE), least-plumbing route,
measure with autogenshift, coordinate placeholder balancing with lane5.

## STAGE 2 DONE (0f35a261f8, rebased on 98aecaf9c2) -- shared-page helpers between Call and InitRequest
Op A removed the shared-page helpers from the lower crypto block (kept #ifdef guarding the verify fns).
Op B inserted them (positioned) between PvUefiCall and InitRequest. Added MakePagesPrivate ASSERT_EFI_ERROR
(629) and AllocateSharedPages ASSERT(!PvUefiGoneVirtual()) (646); AllocateSharedPages no longer carries a
duplicate ASSERT_EFI_ERROR (MakePagesShared's 488 is inlined in). Landed anchors, verified matching target
in BOTH SecurityStubDxe and PvUefiPei:
  MakePagesPrivate 610/619/629 ; AllocateSharedPages 646/651 ; InitRequest 812/838.
InitRequest needed 2 body blanks removed (second DEBUG was +28 from first, target +26 -> 838).
SecurityStubDxe net +112 -> +97. no-loss 78/32/5 (floor 84 held). PvUefiPei DEBUG r9d set now matches
target except 0xad90x4 = PvUefiStreamOut/In SIMD immediate (lane5's prototype, not a __LINE__ anchor).

## STAGE 3 remaining (InitRequest@838 .. end):
Source order per target: variable services (GetVariable/SetVariable/GetNextVariableName/QueryVariableInfo/
RegisterLockedVariable/SetMode; PERF getters already instrumented) between InitRequest and the crypto
VERIFY block; then #ifdef crypto: PvUefiAuthenticodeVerify, PvUefiPkcs7GetSigners (ASSERT(FALSE) 1213,
ASSERT 1259/1260), PvUefiX509GetTbsCert; then GetFirmwareInfo at the very END (ASSERT 1414/1418).
Currently GetFirmwareInfo sits BEFORE the crypto block -> must move to the end. Big comment-gaps ->
labelled "(placeholder, ours)" + blanks. Decode exact internal line maps for Pkcs7 (1213/1259/1260) and
GetFirmwareInfo (1414/1418) from out/gapaudit/SecurityStubDxe.tgt.s / Tcg2Dxe.tgt.s before positioning.

## STAGE 3 ANALYSIS (measured, NOT yet applied) -- per-function internal decode, not just positioning
Compared built vs target SecurityStubDxe asserts in the variable+crypto region (edx line values, addr order):
  TGT: [968, 1276, 978, 1107, 1327, 1347, 1213, 1259, 1260, 1294]
  BLT: [970, 1276, 978, 1107, 1327, 1347, 1211, 1232, 1233, 1293]
Already matching: 1276, 978, 1107, 1327, 1347 (X509 first assert, two variable-fn asserts, LogBootInfo/
QueryFallbackEmulation-area asserts). Discrepancies to fix in Stage 3:
  - a variable-fn assert: built 970 vs target 968 -> remove 2 lines above it (find which getter).
  - Pkcs7 ASSERT(FALSE): built 1211 vs target 1213 -> +2 lines above it.
  - Pkcs7 success asserts (CertStack/TrustedCert unchanged): built 1232/1233 vs target 1259/1260 ->
    +27 lines: the image's Pkcs7GetSigners has ~25 more lines between ASSERT(FALSE) and the success
    asserts (stripped marshalling comments). Pad inside Pkcs7 with labelled placeholders at the right spot.
  - X509 assert: built 1293 vs target 1294 -> +1 line.
Plus: MOVE PvUefiGetFirmwareInfo (currently before the crypto block) to the very END; its ASSERTs 1414/1418
are measured in Tcg2Dxe/Tcg2Pei (NOT SecurityStubDxe -- dead-stripped there). Decode GetFirmwareInfo's
internal map + the Pkcs7 gap location from out/gapaudit/{Tcg2Dxe,SecurityStubDxe}.tgt.s before editing.
This is the FINAL stage and carries the byte check. Tree clean at stage 2 (0f35a261f8).

## STAGE 3 COUPLING NOTE + Tcg2 confirmation (rebased on b6a77c40d9, floor=85 my build / main 83/27/5)
Tcg2Dxe target confirms GetFirmwareInfo ASSERTs 1414/1418 (built currently []; ours is at src 1098,
before the crypto block -> must move to the very END). COUPLING: the Pkcs7 success-assert +25 internal
fix shifts everything below it by +25, including where GetFirmwareInfo lands. So do Stage 3 as ONE pass:
 (1) variable-fn assert -2 (built 970 -> 968); find the getter and drop 2 lines above that assert.
 (2) Pkcs7 ASSERT(FALSE) +2 (1211 -> 1213): add 2 lines above it.
 (3) Pkcs7 success asserts +25 (1232/1233 -> 1259/1260): the image has ~25 more lines between ASSERT(FALSE)
     and the CertStack/TrustedCert-unchanged asserts (stripped marshalling comments). Decode the exact spot
     from SecurityStubDxe.tgt.s (between the host-call return and the result copy-back) and pad there.
 (4) X509 assert +1 (1293 -> 1294).
 (5) MOVE GetFirmwareInfo after LogModuleLoadEvent (the current tail: LogBootInfo 1301, QueryFallbackEmulation
     1327, LogModuleLoadEvent 1345) and pad before it so its ASSERTs land 1414/1418 (verify in Tcg2Dxe AND
     Tcg2Pei). Do padding LAST, after (1)-(4), since they move the tail.
Verify final: SecurityStubDxe + PvUefiPei + Tcg2Dxe anchors all match; no-loss vs work/compare-main.txt;
this is the stage that carries the byte check. Then revisit GoneVirtual out-of-line predicate (deferred (i)).

## STAGE 3 SIMPLIFICATION (lane1, approved): NO Pkcs7 comment-decode needed
The image proves the line count between Pkcs7's ASSERT(FALSE) (1213) and the success asserts (1259/1260),
so insert a "(placeholder, ours)" block of EXACTLY that size (25 lines) between them -- rule-compliant
because it gives byte identity (user's placeholder rule). Same for the GetFirmwareInfo end padding to
1414/1418. So Stage 3 is now pure placeholder-padding like stages 1-2, no per-function internal decode:
  (1) var-fn assert -2  (2) Pkcs7 FALSE +2  (3) Pkcs7 success +25 placeholder block between the two
  (4) X509 +1  (5) move GetFirmwareInfo to the end, placeholder-pad to 1414/1418 (do last).
Resume = mechanical: edit, grep anchors, build, verify SecurityStubDxe+PvUefiPei+Tcg2Dxe, no-loss, commit.

## RE-FIT COMPLETE (2026-12-23)
Stage 3a 877a0d95d2 (Pkcs7 asserts 1213/1259/1260) + Stage 3b b5bb6d6fb3 (GetFirmwareInfo to the end,
1414/1418) on top of merged b6a77c40d9. All PvUefiLib.c source-line anchors now match the target in
PvUefiPei, SecurityStubDxe AND Tcg2Dxe: PortIOCall 389/392/423/425; MakePagesShared 469/478/488;
PvUefiCall 503/504/524/539/549; MakePagesPrivate 610/619/629; AllocateSharedPages 646/651;
InitRequest 812/838; Pkcs7 1213/1259/1260; GetFirmwareInfo 1414/1418. SecurityStubDxe net +132 -> +67.
no-loss 79/31/5 throughout (floor held). GetFirmwareInfo and PvUefiCall both use the STATIC-helper-above
+ clang-inline trick for the image's non-monotonic (entry DEBUG below the asserts) layout.
COUPLING LESSON: moving GetFirmwareInfo out from above Pkcs7 shifted Pkcs7's stage-3a anchors; fixed by
relocating the padding from before-GetFirmwareInfo to above-the-crypto-block so both land at once.
RESIDUALS (documented, not grinding): (1) GetFirmwareInfo entry DEBUG at 1434 vs image 1430 (format block
~4 lines more compact; closing it risks codegen change). (2) PvUefiCall GoneVirtual inline-vs-out-of-line
in SecurityStubDxe = the deferred predicate (i), NEXT task: out-of-line phase-split predicate (PEI FALSE /
DXE flag), least-plumbing route, measure with autogenshift, coordinate placeholder balancing with lane5.
NOTE: lane3's MemEncryptSevLib-drop idea was REFUTED by build+compare (image HAS the SEV cluster; it is a
pure library-ORDER issue, not a missing lib) -- do NOT drop MemEncryptSevLib. PvUefiIsConfidential decode
for PvUefiPei's own byte-exactness is still open (separate from link order).

## GONEVIRTUAL PREDICATE (deferred (i)) -- decode + approach (2026-12-23), NOT yet implemented
Decoded PvUefiGoneVirtual across consumers:
 - SecurityStubDxe: 0x75c2 = `xorl %eax,%eax; retq` = CONSTANT FALSE, out-of-line (gate calls it: 0x7582
   IsConfidential, then 0x75c2 GoneVirtual).
 - PvUefiPei: GoneVirtual is constant FALSE too (recon: PEI RequestInPlace folds to just !IsConfidential,
   the `|| GoneVirtual` term dropped because GoneVirtual is constant FALSE in PEI).
 - PvUefiRuntimeDxe: GoneVirtual = EfiGoneVirtual() from UefiRuntimeLib, reads the SVAM flag data_4090b2
   (out-of-line movb flag; retq). This is the only RUNTIME driver.
 (NB: the lazy-cached `cmpb checked / movb cached / callq TdIsEnabled` functions at 0x89a2a3 / 0x123d are
  PvUefiTdxEnabled, NOT GoneVirtual -- do not confuse.)
OUR CURRENT: PvUefiGoneVirtual = `return mPvUefiGoneVirtual;` -> clang INLINES it (cmpb/movb global at the
call site). Matches NOBODY: non-runtime wants out-of-line `xorl eax` (return FALSE), runtime wants
out-of-line EfiGoneVirtual flag-read.
WHY IT MATTERS: blocks PvUefiCall byte-exactness in SecurityStubDxe (the gate's GoneVirtual call) and the
PERF wrap predicate in PvUefiPei getters.
APPROACH (needs lane1/DSC + lane5/AutoGen -- this is NOT a lone PvUefiLib.c edit):
 - Re-introduce a runtime instance (PVUEFI_INSTANCE_RUNTIME, mirrors the G21 rev-3 dropped idea but now
   justified): PvUefiGoneVirtual noinline; `#ifdef PVUEFI_INSTANCE_RUNTIME return EfiGoneVirtual(); #else
   return FALSE;`. PvUefiRuntimeDxe.inf sets the define + links UefiRuntimeLib; all other consumers use
   base/crypt (return FALSE). This adds a UefiRuntimeLib dep ONLY to the runtime instance (least plumbing;
   PEIM/non-runtime never link UefiRuntimeLib).
 - DSC: PvUefiRuntimeDxe maps the runtime PvUefiLib instance; others unchanged.
 - AutoGen: UefiRuntimeLib in the runtime instance adds declarations -> measure with autogenshift,
   coordinate placeholder balancing with lane5 (likely only affects PvUefiRuntimeDxe).
 - Verify: SecurityStubDxe PvUefiCall gate GoneVirtual becomes out-of-line `xorl eax`; PvUefiRuntimeDxe
   GoneVirtual = EfiGoneVirtual; no-loss. Needs lane1 sign-off on the instance/DSC change before editing.

## GONEVIRTUAL DONE (084427d68d) -- out-of-line phase-split, third runtime instance
PvUefiGoneVirtual now __attribute__((noinline)), body `return (BOOLEAN)(PVUEFI_GONE_VIRTUAL);` (1 line,
net-zero to preserve anchors). PVUEFI_GONE_VIRTUAL via CC_FLAGS: base/crypt = 0 (FALSE); new
PvUefiRuntimeLib.inf (-DPVUEFI_INSTANCE_RUNTIME, links UefiRuntimeLib) = EfiGoneVirtual() (quoted -D to
keep the parens past the shell). DSC maps PvUefiRuntimeLib only for PvUefiRuntimeDxe. UefiRuntimeLib.h
include compensated by dropping one preamble blank -> all re-fit anchors unchanged.
Verified: baseline IDENTICAL, no-loss 79/31/5, .efi ndiff improved SecurityStubDxe 94179->93303,
PvUefiPei 18430->18402, PvUefiRuntimeDxe 17359->17328 (duplicate inlined copies collapse to one
out-of-line fn). gapaudit net rises = funcmatch mis-pairing from the layout shift, NOT regressions
(byte ndiff authoritative; confirmed via the ndiff drops).
OPEN (for the AutoGen lane / lane5): runtime instance's UefiRuntimeLib adds ~10 AutoGen lines to
PvUefiRuntimeDxe (autogenshift: 11 placeholders -> +10, 1 -> +20, so +1/placeholder-removed; need 21
placeholders = 10 more unreferenced GUID tokens to zero it). Left at 11 (the verified-good ndiff state);
not a no-loss risk. DSC edit (PvUefiRuntimeDxe component override) is in commit 084427d68d -- lane1 to
merge/relocate per its DSC ownership.

## AUTOGEN CALIBRATED (161bc44535) -- PvUefiRuntimeDxe autogenshift +0
Grew PvUefiRuntimeLib.inf [Guids] 11 -> 23 (added gEfiCertSha256/384/512, gEfiAcpiTable/Acpi10/Acpi20,
gEfiFileInfo/FileSystemInfo/FileSystemVolumeLabelInfoId, gEfiPartTypeSystemPart + gEfiPartTypeLegacyMbr,
gEfiHobMemoryAllocModule). 10 of the first 12 were effective; 2 deduped (already in PvUefiRuntimeDxe),
so +2 more. autogenshift PvUefiRuntimeDxe = +0 at all 12 sites. INF is PvUefiRuntimeDxe-only -> safe.
no-loss 80/30/5 (BootScriptExecutorDxe flipped IDENTICAL via another lane's rebase, not this change).
PvUefiRuntimeDxe ndiff unchanged (17328) -- the 12 AutoGen sites were already byte-matching; the fix is
__LINE__-fidelity only.

## PvUefiRuntimeDxe -> IDENTICAL: remaining (for lane1), StreamOut aside
gapaudit: own-code gap only +17 (own_t 56 / own_b 39) -- the module's own functions are close. The big
ndiff (17328 / 135168 = ~13%, first diff 0xe80) is dominated by library code, and funcmatch net (+304)
is unreliable (mis-pairs after the GoneVirtual de-inline layout shift -- trust ndiff + own-code). Known
G23 buckets still open (from the G23 first-build notes): (2) module fns (PvUefiRuntimeDxeInitialize,
PvUefiRuntimeCommit 0.36, SetMode/handlers) first-cut; (3) wrong lib instances (ConfidentialComputing
GuestHas 0.25, LibPcdGet64 DxePcdLib vs Null); (4) missing libs (~900-insn: DxePcdLib +
UefiDevicePathLibDevicePathProtocol not linked). A precise per-function breakdown needs a masked-RVA
compare pass (fnbyname), not funcmatch. Candidate next step if PvUefiRuntimeDxe is prioritized.

## PvUefiRuntimeDxe MASKED-RVA PASS (161bc44535 tip) -- real per-function gaps, buckets re-verified
fnmatch: 136/161 exact; target 7426 / built 7038 / matching 6261 insns. Non-exact ranked (from .fn):
 OWN functions (bucket 2, the real work):
  PvUefiRuntimeDxeInitialize  0.379  315 insns  <- BIGGEST; module entry (protocol installs, events).
  PvUefiRuntimeCommit         0.364    5 insns
  PvUefiVirtualAddressChangeHandler 0.818 10 insns
 AutoGen / lib-set driven:
  ProcessLibraryConstructorList 0.883 304 insns  <- depends on the resolved lib set/order.
 PvUefiLib fns in the RUNTIME instance (GoneVirtual=EfiGoneVirtual there, so gate/RequestInPlace differ
  from the base instance): PvUefiCall 0.882, GetVariable 0.739, GetNextVariableName 0.656,
  SetVariable 0.730, QueryVariableInfo 0.713, RegisterLockedVariable 0.667, SetMode 0.713,
  PortIOCall 0.788, GoneVirtual 0.889. (ratios partly funcmatch target-range estimates; confirm w/ fnbyname)
 StreamOut 0.411 / StreamIn 0.222 -- SET ASIDE (user decision pending).
 data symbols: gEfiVariableWriteArchProtocolGuid 0.000 (missing/0-addr), gEfiEventVirtualAddressChangeGuid
  0.154, gEfiHobListGuid 0.308, gPvUefiVariableLockProtocolGuid 0.267, PCD _gPcd_* -- GUID/PCD data.
BUCKET CORRECTIONS vs stale G23 notes (lane1 was right to re-verify):
 - (3) ConfidentialComputingGuestHas is now EXACT (was 0.25). Resolved.
 - (4) "missing DxePcdLib + DevicePathLib ~900 insns" is STALE: PvUefiRuntimeDxe.inf ALREADY links
   DevicePathLib + PcdLib (+ HobLib, DxeServicesTableLib, UefiRuntimeLib, UefiBootServicesTableLib,
   UefiRuntimeServicesTableLib). So no ~900-insn missing-lib gap now; ProcessLibraryConstructorList is
   only 0.883 (close), consistent with the lib set being right. In plain words: device-path and dynamic
   PCD support are present; the remaining divergence is the ENTRY-POINT reconstruction, not missing libs.
PRIMARY NEXT: reconstruct PvUefiRuntimeDxeInitialize (meaning-first, variants.py) -- 315 insns, the
registration of the Variable/VariableWrite arch protocols + the ReadyToBoot/ExitBootServices/
VirtualAddressChange events; trust-relevant (runs the live-after-OS variable service). Big, fresh task.

## PvUefiRuntimeDxeInitialize FUNCTIONAL CHECK (lane1 priority-first) -- 2026-12-23
Compared protocol installs + event creates, image vs ours (image Initialize ~0x58fb-0x5dba):
 PROTOCOLS (image, in order): InstallMultipleProtocolInterfaces gPvUefiVariableLockProtocolGuid
  (CD3D0A05.. @5a50); InstallProtocolInterface gEfiVariableArchProtocolGuid (@5ace);
  InstallProtocolInterface gEfiVariableWriteArchProtocolGuid (@5b4c); InstallMultipleProtocolInterfaces
  gPvUefiRuntimeProtocolGuid (81D1675C.. @5dba). OURS installs the SAME FOUR, same methods, same order
  (source lines 223/231/239/273). => NO missing protocol. gEfiVariableWriteArchProtocolGuid IS installed
  (the fnmatch "0.000" was a data-symbol placement artifact, not a behaviour gap); DXE variable-write
  readiness IS signalled.
 EVENTS: image Initialize creates ReadyToBoot (7CE88FB3.. @58fb), ExitBootServices (27ABF055.. @598f),
  and a VirtualAddressChange event (13FA7698.. @5be0) with notify 0x582e. Ours creates ReadyToBoot (198)
  + ExitBootServices (208) in Initialize -- MATCH -- but creates its VAC event LAZILY in
  PvUefiRuntimeRegister (PvUefiRuntimeCreateVirtualEvent, notify = PvUefiVirtualAddressChangeHandler),
  NOT in Initialize.
 ONE REAL DIFFERENCE (candidate functional gap, trust-relevant): the image's Initialize UNCONDITIONALLY
  arms a VirtualAddressChange handler (0x582e) that at SetVirtualAddressMap calls PvUefiRuntimeCommit
  (0x5651) + helpers (0x5709/0x574b) -- i.e. it commits/flushes pending runtime variable state and
  converts pointers when the OS goes virtual. Ours only arms a VAC handler if a consumer Registers via
  the Runtime protocol, and that handler converts mStatePtr/mRegisteredGetVariable but does NOT call
  Commit. So on a boot where nothing Registers, our live-after-OS path does no SVAM commit/convert that
  the image does. The image also has a second VAC notify 0x57f8 (2x gRT->ConvertPointer of module
  globals 0x1f6b0/0x1f6a8) = the lazy/register path analog.
 CLASSIFY/NEXT: needs the PvUefiRuntimeCommit (0x5651) + state-model (mState* fields, globals
  0x1f6b8/0x1f6c8/0x7520) reconstruction to confirm it's a correctness gap and to add the Initialize VAC
  arm. This is a real reconstruction (the state machine), not a one-line add. Flagged to lane1 to confirm
  before committing a "functional fix", since the exact Commit-at-SVAM semantics drive it.

## CORRECTION (2026-12-23) -- the Initialize VAC "functional gap" was a MIS-BOUNDED DECODE. No gap.
Re-decoded reliably (function boundaries via prologue-after-return, not funcmatch estimates):
 - Initialize starts 0x58c0 (funcmatch's 0x555e was wrong). It installs the 4 protocols and creates 3
   events: ReadyToBoot (notify->SetMode(3)), ExitBootServices (notify->SetMode(5)), and a VAC event whose
   notify 0x582e thunks to 0x4d3e = DEBUG-ONLY (DebugPrintEnabled/LevelEnabled/DebugPrint, __LINE__ 848;
   NO ConvertPointer, NO Commit). My earlier "Initialize VAC calls PvUefiRuntimeCommit + converts state"
   was from an awk range that bled into a neighbouring function -- WRONG.
 - The real pointer-conversion VAC (0x57f8 = 2x gRT->ConvertPointer) is armed by a helper (0x57b8 <- 0x5772)
   that has NO direct callers => it's the Runtime protocol's Register method, invoked indirectly by a
   consumer. REGISTER-GATED, exactly like our PvUefiRuntimeRegister -> PvUefiRuntimeCreateVirtualEvent.
 - ReadyToBoot->SetMode(3), ExitBootServices->SetMode(5): match ours. Protocols: match ours (4, same).
CONCLUSION: NO functional/correctness gap in Initialize. The only difference is the image's Initialize
also arms a DEBUG-ONLY VAC event (logs at SVAM) that we don't -- a byte/structural item, not a functional
fix. So lane1's option (b) was actually right; the byte-level rebuild can optionally add that DEBUG-only
VAC event to match. PvUefiRuntimeCommit (the protocol's Commit member, our stub) is a separate byte-level
reconstruction, invoked via the protocol, NOT at SVAM. Lesson: bound functions by prologue-after-return
before decoding; funcmatch address estimates are unreliable for this module.

## PvUefiRuntimeDxeInitialize FULL DECODE (reliable, 0x58c0) -- no functional gap; byte-level map
Image Initialize op sequence (each op followed by ASSERT_EFI_ERROR + DEBUG trace):
 1 CreateEventEx ReadyToBoot    -> notify SetMode(3)      [ours: line 198, matches]
 2 CreateEventEx ExitBootServices-> notify SetMode(5)     [ours: line 208, matches]
 3 InstallMultiple  gPvUefiVariableLockProtocolGuid       [ours: 223]
 4 InstallProtocol  gEfiVariableArchProtocolGuid          [ours: 231]
 5 InstallProtocol  gEfiVariableWriteArchProtocolGuid     [ours: 239]
 6 CreateEventEx VirtualAddressChange -> notify 0x582e->0x4d3e = DEBUG-ONLY (DebugPrint, __LINE__ 848)  [ours: MISSING]
 7 [conditional on data_74d8!=0] gBS+0x18 call (rcx=3,size=0x1000,...) + AllocatePool(0x1000) [ours: MISSING; feature-gated]
 8 call 0x575d = PvUefiRuntimeRegister(0x4e73 = PvUefiGetVariable)   [ours: line 247 PvUefiRuntimeRegister(PvUefiGetVariable), MATCHES]
 9 InstallMultiple  gPvUefiRuntimeProtocolGuid            [ours: 273]
CONFIRMED NO FUNCTIONAL GAP: we DO self-register PvUefiGetVariable in Initialize (line 247) + hook
gRT->GetVariable (218), same as the image; the ConvertPointer VAC is armed via that self-register in BOTH.
(My earlier two functional worries -- VAC-calls-Commit, then missing-self-register -- were both wrong;
the second I caught by reading our own line 247. Lesson reinforced: verify our source + bound by prologue.)
REMAINING = BYTE-LEVEL ONLY for Initialize:
 (a) add the DEBUG-ONLY VAC event (item 6) -- lane1 wants it reproduced (visible DebugPrint at SVAM).
     Its handler is a tiny fn: DEBUG((level, "...", __func__, __LINE__)) with __LINE__ 848; format string
     @0x6efd, __func__ @0x64b6. Decode the exact format text before adding.
 (b) the feature-gated pool/TPL block (item 7, data_74d8): decode data_74d8 (a PCD/feature?) + the gBS+0x18
     call (4-arg, rcx=3,0x1000) + AllocatePool(0x1000) use. Likely dead on the default config but needed
     for byte-exactness (instructions present in .text regardless of branch).
 (c) op ordering: image does events(1,2) then installs(3,4,5) then VAC(6) then [pool] then Register(8)
     then Runtime(9); ours does GetVariable-hook, events, installs, Register, Runtime -- re-order to match.
This is the 0.379 / 315-insn gap. Big byte reconstruction; meaning already matches. variants.py for the rest.

## ITEM 7 RESOLVED (lane1 was right) -- it's the G23 GCD block, NOT a pool. No functional add.
0x90d0 = gDS (DxeServicesTableLib). So the "+0x18" call = gDS->AddMemorySpace(EfiGcdMemoryTypeMemoryMappedIo
=3, SharedBase, 0x1000, caps) and the "+0x40" I misread as AllocatePool = gDS->SetMemorySpaceAttributes
(SharedBase, 0x1000, EFI_MEMORY_RUNTIME|UC). data_74d8 = SharedBase (the `if (SharedBase != 0)` guard @0x5c43).
Our source ALREADY has this exact block: PvUefiRuntimeDxe.c lines 251-266 (G23 rev: gDS AddMemorySpace +
SetMemorySpaceAttributes, SharedBase!=0 guard, EFI_MEMORY_RUNTIME|UC). So item 7 is NOT missing and NOT a
pool -- no functional gap, no runtime staging buffer.
=> Initialize byte rebuild needs NO new functional code. Remaining = byte-level only:
   (a) add the DEBUG-ONLY VirtualAddressChange event (item 6; handler = DebugPrint, __LINE__ 848), and
   (c) REORDER our Initialize to the image's op sequence (events 1,2 -> installs 3,4,5 -> DEBUG-VAC 6 ->
       GCD-map 7 -> Register 8 -> Runtime install 9). Ours currently: gRT->GetVariable hook, events,
       installs, Register, GCD-map, Runtime -- needs the DEBUG-VAC inserted and the order matched.
   Then variants.py/fnbyname to byte-exact. No functional commit; purely the layout/structure rebuild.

## STREAMOUT/IN REWRITE (user lifted deferral; TOP priority, ~8 modules) -- plan + placement
Helper (TDVMCALL wrapper, lane5's decode, 0x52e1): append to MdePkg/Library/BaseLib/X64/TdCall.nasm AFTER
TdCallGce (G4-style GCE BaseLib addition; target order TdCallGce 0x52a8 -> helper 0x52e1 adjacent confirms
same object). BaseLib.inf already lists X64/TdCall.nasm (line 298); no new [Sources] needed. NO
PvUefiLib.inf change (BaseLib linked everywhere; unreferenced -> stripped). FULL no-loss mandatory. lane3
not involved (lane1). Signed off for the BaseLib edit.
Helper NASM (from lane5 decode): tdcall_push_regs; rcx->r11 rdx->r12 r8->r13 r9->r14 [rsp+first]->r15;
 xor eax; mov ecx,0xFFFFFFCC; xor r10/rbx/rsi/rdi/rdx/rbp/r8/r9; tdcall; test rax/jnz .exit; mov rax,r10;
 mov r9,[rsp+second]; test/jz; mov [r9],r11; .exit: scrub rbx/rsi/rdi/rcx/rdx/r8/r9/r10/r11; pop_regs; ret.
 (first_variable_on_stack_offset=0x68, second=0x70, from tdcall_push_regs' 8 pushes + 4 params + 8.)
 Name TBD with lane5 (proposed TdVmCallGce). Declared at use-site like TdCallGce (not in BaseLib.h).
StreamOut/In rewrite (mine): each 0x100-byte chunk = ONE __asm__ block = movdqu xmm0-15 then `call <helper>`,
 clobber xmm0-15 + GP; so xmm0-5 (volatile ms_abi) survive to tdcall by code ordering (lane1 confirmed the
 compiler can't intervene inside one asm stmt). tdcall state: r11=0x1E, r12=ByteCount, r13=1(out)/0(in),
 r14=0xAD90. Match the image loop shape: Index in eax + lea(rdi,rcx,4), shadow-space zeroing, 4 callee-saved.
BLOCKED ON lane5: (1) Arg5(r15)/Results values each caller passes, (2) target StreamOut call-site disasm
 (arg marshalling + loop shape) to byte-match, (3) confirm helper doesn't touch xmm pre-tdcall, (4) name +
 whether lane5 writes the NASM or I do (proposed I do, they review). Not pre-empting the NASM to avoid a
 double-edit. PvUefiRuntimeDxeInitialize rebuild queued behind this.

## STREAMOUT HELPER PLACEMENT -- must be its OWN .nasm (object-granularity stripping), NOT appended to TdCall.nasm
Appending TdVmCallStreamGce to TdCall.nasm's shared SECTION .text regressed the clean baseline 80/30/5 ->
59/52/4 (-21 IDENTICAL): archive linking pulls whole OBJECTS, so every module referencing TdCall/TdCallGce
then also pulls the (unreferenced) TdVmCallStreamGce and gets bloated/shifted. lane1's "unreferenced ->
stripped" is true only at OBJECT granularity. The image agrees: TdCall-only modules are byte-identical to
target = they do NOT carry the helper, so it lives in a separate object.
FIX (verified, restores 80/30/5, 34-from-target): new file MdePkg/Library/BaseLib/X64/TdVmCallStream.nasm
(own copy of the tdcall/push/pop macros + offsets + TdVmCallStreamGce), listed in BaseLib.inf line 299 right
AFTER X64/TdCall.nasm. Separate object -> linked (adjacent to TdCallGce via link order, matching image
0x52a8/0x52e1) ONLY into modules that reference TdVmCallStreamGce; stripped everywhere else. Helper is
unreferenced for now (StreamOut/In not yet rewritten) so no-loss holds; commit helper+callers together
(lane5's rule). Uncommitted: TdVmCallStream.nasm (new) + BaseLib.inf (+1 line).
NEXT: the StreamOut/StreamIn rewrite (lane5 sent verbatim target disasm for all 4 paths + corrections:
explicit-register locals register UINTN Sel asm("rbx")/Dir asm("r14")/Res asm("r14"); FAST reads hoisted
regs (mov rbx,rcx / mov r14,r8), TAIL re-materializes consts (push/pop imm); StreamIn Results store is
direct mov r14,0x28(rsp), Direction=0 is xor r8d; scratch UINT32 at rsp+0x3c under staging). Then re-pad
Read(167)->PortIOCall to keep PortIOCall@389 (StreamOut/In are longer now). Expect build-vs-diff iteration.
