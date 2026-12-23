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
