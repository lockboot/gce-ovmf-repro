---
name: fallback-emulation-levers
description: BdsDxe FallbackEmulationLib (GetBootInfo/FindBootCsv* CSV set) byte levers -- the compact close-status fold works; frame/counter/reg residuals are allocator-bound
metadata:
  type: project
  modified: 2026-12-25T17:11:23.489Z
---

BdsDxe FallbackEmulationLib.c (GooglePkg/Library/FallbackEmulationLib/, CRLF, NO ASSERT/__LINE__ so
line-count-neutral not required). 9 non-exact fns (the CSV/fallback set); decode in
work/lane3/notes/fallback-emulation-hlil.md.

**CORRECTION (lane4, G170/G171 session): the image close-status fold is the BRANCHLESS MIN-SELECT,
not the simple cmovns.** The target disasm at every close site is `movq %rax,%rcx; sarq $0x3f,%rcx;
andq %rax,%rcx; cmovnsq %rcx,Status` = `rcx = min(CloseStatus,0) = EFI_ERROR(CloseStatus)?CloseStatus:0`
then cmovns into Status. G160's simple `if (!EFI_ERROR(Status)) Status = CloseStatus;` compiles to a
plain `cmovnsq %rax,Status` and is MISSING the sar;and -- a partial/misread, not exact. The source that
reproduces the sar;and;cmovns is the PURE TERNARY (no `if`, so clang emits a branchless select):
`Status = EFI_ERROR (Status) ? Status : EFI_ERROR (CloseStatus) ? CloseStatus : EFI_SUCCESS;`
Verified: the `if`-wrapped ternary compiles to a BRANCH (testq;js); only the bare ternary gives cmovns.
Applying it (rrdiff best-win): GetBootInfo 0.675->0.722, FindBootCsvDirectory 0.966->0.989. Per lane3's
own byte-ndiff caveat below, total ndiff rose (cascade) -- IGNORE it; the per-fn ratio is the signal.
After close-status fixed, FindBootCsvDirectory's only residuals are (a) a `if (SubDir != NULL)` close
guard the image keeps (ours proves it non-NULL at line 573 `|| SubDir==NULL`, so clang DCEs it -- the
image's line-573 likely omits that term) and (b) a tail block. GetBootInfo still has the r14-vs-rsi
Status reg + prologue-callee-saved residuals below.

(Superseded) lane3's original claim: image uses the simple `if (!EFI_ERROR(Status)) Status=CloseStatus;`
(cmovns), NOT the verbose `&&` branch. G160 committed that simple form (93c5a1d5da). It helped vs the
verbose branch but is NOT the image form; see correction above.

**G172 (lane4): branchless close-status ternary at all 4 sites (refines G160).** Committed 5fd6b91a48.
**G173 (lane4): FindBootCsvDirectory now BYTE-IDENTICAL.** Committed 80fa03ec88. After G172 its only
residual was a `if (SubDir != NULL)` term the image keeps on the subdir close (testq;je before the
cmpq vs BootInfo->CsvDir). OpenFile returns success only with a non-NULL handle, so the term is
behaviour-identical, but clang does NOT prove SubDir non-NULL across the `if(!IsDir)` branch + the
FindBootCsvWithinDirectory call, so it keeps the test instead of DCEing it. Source fix (line-neutral):
`if ((SubDir != NULL) && (BootInfo->CsvDir != SubDir))`. This closed BOTH the null-guard AND the tail
diff at once -> 180/180 exact. LESSON: a "redundant" NULL check the image keeps is a real source lever
when clang can't prove non-NULL across an intervening branch+call -- try adding it before concluding
allocation-bound. Same shape may help FindBootCsvWithinDirectory's Csv==NULL / Info==NULL guards.

**GetBootInfo + FindBootCsvWithinDirectory: subtle register-assignment/spill IR differences that
survive every source lever tried (re-confirmed lane4; word write-ups as source/IR diffs, NOT
"allocation-bound" per lane1):** GetBootInfo (0.722): image keeps Status in callee-saved %r14 from the top
(movabsq EFI_INVALID_PARAMETER,%r14) with a COMBINED null-check (sete/orb/jne); ours puts Status in
caller-saved %rsi and SHORT-circuits (je/je/je), hoisting BootInfo->rbx before the check. reg-subs
r14<->rsi(11x), r15<->r14(9x). FindBootCsvWithinDirectory (0.752): image keeps 4 values in callee-saved
(rbp/rbx/r12/r15, frame 0x58); ours spills one (frame 0x68); plus the counter down-count (pushq $0x18;
subl $1,%ebx;jb) vs our up-count. Levers exhausted by lane3 (return-unify, zero-before-check+goto Done, UINT32
counter, null reorder) + lane4 (close-status now correct; lane1's targeted GetBootInfo try
`Status = EFI_INVALID_PARAMETER;` first + null checks joined with bitwise `|` + `return Status`
= BYTE-NEUTRAL: clang canonicalizes `|` back to short-circuit je/je/je, so it does NOT force the
image's combined sete/orb/jne). The combined-vs-short-circuit null-check and Status-in-r14-vs-rsi are
the observable IR diffs; same class as [[platformpei-minus64-regalloc]], describe not defeat
([[no-regalloc-defeat-framing]]). rrdiff.py (tools/) is the per-fn reverse-rename differ used throughout.

**Residuals are allocator-bound (confirmed lane5's regalloc classification), source edits don't steer:**
- GetBootInfo frame 0x68 (image) vs 0x60 (ours) = image keeps Status in a callee-saved reg (%r14) from
  the top (init EFI_INVALID_PARAMETER) and UNIFIES the bad-arg return with the Done return through one
  `movq %r14,%rax` tail, needing a 4th callee-saved reg (%r12 push). Also a branchless combined
  null-check (sete/orb/one jne) vs our short-circuit je/je/je. Tried `Status = EFI_INVALID_PARAMETER;
  return Status;` to force the unify -> BYTE-IDENTICAL output (clang won't merge the no-cleanup early
  return with the cleanup Done return). Not steerable.
- FindBootCsvWithinDirectory frame 0x68 (ours) vs 0x58 (image): here OURS spills more; the image puts
  4 values in callee-saved regs (%rbp/%rbx/%r12/%r15), ours uses 3 + extra stack. Downstream symptom:
  the loop guard `if (Remaining-- == 0)` compiles DOWN-counting 32-bit in the image (pushq $0x18; subl
  $1,%ebx; jb) but UP-counting 64-bit in ours (pushq $-0x18; testq %r12). Narrowing Remaining UINTN->
  UINT32 had ZERO effect (clang promotes/ignores). The induction direction is an allocator artifact,
  not a source form.

G160 = the close-fold (committed 93c5a1d5da on lane3-repro, assigned by lane1; my ledger block is now
G160-G169, G110-G119 exhausted).

Further residual tries after lane1 pushed back on "allocator-bound" (all behaviour-identical, all
FAILED to move the structure):
- GetBootInfo `Status = EFI_INVALID_PARAMETER; <zero ptrs before check>; if (bad) goto Done;` (single
  exit): funcmatch 0.654->0.636 (per-function WORSE) and BdsDxe byte ndiff UP. It forces the slot-zeroing
  BEFORE the null-check, but the image zeroes AFTER (its bad-arg path skips cleanup via a no-cleanup
  tail). The "+28 module instruction-matching" it showed was cascade noise, not local progress. Reverted.
  The image's true shape is the literal `return` + clang keeping Status in callee-saved %r14 and
  tail-merging the two returns -- our clang declines (the plain `return Status` form is byte-identical to
  returning the literal). Not steerable.
- FindBootCsvWithinDirectory counter: tried UINT32 Remaining (no-op) and explicit pre-check
  `if (Remaining == 0){err} Remaining--;` (no-op). THREE behaviour-identical forms of `Remaining-- == 0`
  all compile to `pushq $-0x18` (up-count from -24, 64-bit) in our clang while the image emits
  `pushq $0x18; subl $1,%ebx; jb` (down-count from +24, 32-bit). Same source, different codegen =>
  codegen/compiler difference, NOT a source form. Park.

BYTE-NDIFF CAVEAT learned here: for a far-from-exact DIFF module (BdsDxe ~48% different), compare.py
byte ndiff is dominated by rip-disp cascades and a few-instruction change can move it either way;
it's NOT a reliable per-function signal and the cross-rebase baseline is invalid. Use funcmatch per-fn
ratio / asmdiff for small per-function levers.

So: frame/reg/counter deltas across the set are clang allocator+canonicalization tie-breaks, same class
as [[platformpei-minus64-regalloc]]. See [[shared-stack-slot-means-by-pointer-param]] /
[[local-var-type-narrows-global-read]] for the kinds of asymmetry that DO yield -- none present here.

LANE3 SPLIT (lane4 kept GetBootInfo/FindBootCsvDirectory/FindBootCsvWithinDirectory + close-status;
lane3 took the other 6). Three NEW clean source levers found (all behaviour-faithful):
- G200 GetFileInfo BYTE-EXACT: cache the deref in a local `EFI_FILE_INFO *Info = *Buffer;` and read
  Info->Size/Attribute (image keeps it in one register across both reads; also RESEATS the Buffer/IsDir
  callee-saved pair -> the register permutation collapsed). PLUS null-check order (Buffer, File,
  BufferSize, IsDir). LESSON: a deref-cache local is the GetFileInfo analog of lane4's redundant-null
  lever -- try it before calling a permutation allocator-bound.
- G201 ProcessCsv BYTE-EXACT: write the 4-handle guard as the null-OR form `(A==NULL)||...||(D==NULL)`
  instead of `!((A!=NULL)&&...)`; the OR-of-nulls form makes clang place the DEBUG+return block INLINE
  (image layout) not out-of-line. (Contrast [[clang-canonicalizes-control-flow]]: De Morgan form CAN
  change block PLACEMENT even though the comparison bytes canonicalize.)
- G202 ParseCsvAndAddBootOption 0.977->0.990 (NOT exact): DEBUG logs (UINT32)Option.OptionNumber (32-bit
  movl, field is UINTN); CSV error-dump args (UINT8)*Ptr then *Ptr (char=low byte, hex=full CHAR16).
  3 residual insns scheduling-level (Status store slot, loop %10 countdown vs Index/Ptr incr order, tail
  jmp) -- no isolated lever.
Lane3 committed the one clean image fact in each then PARKED the rest as subtle source/IR differences
(NOT "regalloc wall" -- see [[no-regalloc-defeat-framing]]), each with OPEN LEVERS still untried:
- ReadFileToNewBuffer (G205): RESOLVED by ghidradiff (lane5+lane6, 2026-12-25). The real lever (HUNK 1,
  found by ghidradiff pseudo-C diff): the ReadSize clamp `MIN (MaxSize, (UINTN)Info->FileSize)` must be
  written `MIN ((UINTN)Info->FileSize, MaxSize)` (FileSize-first, as the image) -> -0x4 -> -0x3 and fixes
  the WHOLE arg permutation (prologue byte-identical). Held at work/lane6/readfile-min-swap.patch (base
  G260 14d659457a), lane6's to land with the flip. REMAINING register-only (ghidradiff-confirmed, no
  source handle): F2 = the +3 return-join register (image rsi->rbx->rax, ours rsi->rax -- invisible in
  pseudo-C, both `return Status`); F3 = the `&&` in `if ((Data!=NULL) && EFI_ERROR(Status))` (image
  Data-first = our source; ours canonicalizes Status-first REGARDLESS of C operand order -- clang picks
  it by the Done-region register state, 0-byte). The Done region decompiles STRUCTURALLY IDENTICAL both
  sides (only the format-string ADDR consts + the && order), so NO Done-region source difference moves
  the return-join. HOLD at -0x3; awaiting lane2's permuter to move the join to rbx. lane6 owns it.
- CompareCsvTargetToBootLoader (G203, 0.825): observable diff = address-taken locals colored to different
  frame offsets + the 3-term null guard branchless (image) vs short-circuit (ours). Open levers: match the
  local DECLARATION ORDER to the image's slot order (read it off rrdiff); a redundant non-NULL guard the
  image keeps across the open+call (lane4's G173 lever). (`|` bitwise does NOT force branchless -- clang
  canonicalizes it back, confirmed.)
- EmulateFallbackShim (G204, 0.888): observable diff = image seats fewer values in callee-saved (ours
  pushes 3 extra: rsi/rdi/rbp) + BootInfo-struct stack-slot base + loop-compare operand order (cmpq
  Index,HC;jbe vs cmpq HC,Index;jae). Open levers: reduce live-across-call locals (hoist BootInfo init,
  split the loop body to a helper); write the loop guard as `HandleCount > Index` to flip the cmp operands.
rrdiff.py is in main tools/ (copy to lane for use; resync misses it).

LANE3 live-range-method pass on GetBootInfo + FindBootCsvWithinDirectory (lane1 reassigned these from
lane4; both still parked as register-seating residuals, nothing committed):
- GetBootInfo: NEW -- reordering the null-check to the image's operand order `(BootInfo==NULL) ||
  (Sfs==NULL) || (Found==NULL)` FLIPS clang from short-circuit (je/je/je) to the image's MERGED
  sete/orb/jne (rrdiff 0.722->0.755). BUT it then shrink-wraps the callee-saved pushes past the check
  (new mismatch; image pushes upfront) because our bad-arg path returns the literal in caller-saved rsi,
  whereas the image returns Status in callee-saved r14 (pushed upfront for Status's whole-fn live range).
  `Status=EFI_INVALID_PARAMETER; return Status;` does NOT force r14 (clang splits the early-return
  constant from the Status variable; the bad-arg return exits before any call). A merged-OR's operand
  order is not necessarily source order, so the reorder is NOT committed (lateral: gains the check,
  loses the prologue, +4 insns). To get image seating you'd need the bad-arg exit to flow through Done
  so Status stays one live range -> r14, but Done reads all 4 pointer locals so they'd need init BEFORE
  the check and the image zeroes them AFTER (lane4's zero-before was worse). No clean resolution.
  TESTED (lane1's idea, DID NOT WORK): a SECOND label `Exit:` after the Done cleanup, `goto Exit` on
  bad-arg (skips cleanup so no pre-init needed), Status set before the check, image-order merged check.
  Byte-identical to reorder-alone (0.755): Status STILL in rsi, pushes STILL shrink-wrapped. clang keeps
  the bad-arg INVALID_PARAMETER constant caller-saved (its range top->check->Exit has no call) and
  coalesces it separately from the main Status variable at the Exit phi. The goto-Exit does NOT force
  the r14 seating. Reverted (lateral: merged check gained but shrink-wrap introduced, +4 insns). PARKED.
- FindBootCsvWithinDirectory: both sides already MERGE the null-check. Image keeps Dir/Buffer/BufferSize
  in callee-saved rbp/r12/r15 + Remaining in rbx (4 callee-saved, frame 0x58); ours spills BufferSize
  (frame 0x68, 2 extra slots). Same params/loop, worse coloring. Open lever: free a callee-saved reg by
  shortening whatever ours keeps live longer than the image (up-count-from-(-24) Remaining vs image's
  down-count `subl $1,%ebx;jb`; or Info/Slot/Csv ranges). lane4's UINT32-Remaining had no effect.

BEAM-CONFIRMED (lane3, varbeam, GATE=EXACT): neither flips with any SAFE operator.
- GetBootInfo: _orig d-ins 64 -> best 61 (3x stmtswap init-block reorder), non-flipping. Status-in-r14.
- FindBootCsvWithinDirectory: _orig d-ins 65 -> best 65 (NO improvement). down-counter + BufferSize spill.
No current operator targets loop-induction direction (the FindBootCsv down/up-count) -- that's the open
gap. Don't re-sweep these with the SAFE beam; they need a new operator or hand work. (GATE lesson: a
reverted experiment leaves out/'s .obj stale -> GATE FAILED ~function-size bytes; REBUILD the module
before sweeping. See README-varsearch "stale build object".)

FULL BATCH (lane3, size objective): all 6 BdsDxe non-exact + GptTable swept, GATE=EXACT, NO SAFE
bytes-exact and NO FAITHFUL size-exact. Two caveats for the SIZE objective:
- varbeam's dsize is only as good as the TARGET RANGE; fnbyname's auto-estimate OVERestimates image
  sizes for these (every delta came out negative, contradicting BdsDxe being +0x40 bigger). Pin ranges
  with fnbound/verify-lead before trusting dsize (as lane6 did for its set).
- A size-exact hit can be COINCIDENTAL: ReadFileToNewBuffer dbgargs.swap1_2 hit the (estimated) size
  but d-ins ROSE 21->23 -- it games size by diverging from the image, not a faithful fix. RULE: a real
  size fix lowers (or holds) d-ins too; if d-ins rises, the size-match is coincidental, don't commit.

ACCURATE CALLER-PINNED SIZES (lane3, resolves the dsize-sign confusion above). Method: image start =
call target in a byte-exact caller (calltargets.py "ours=FN image=img0xADDR"); merge with unique
24-byte-prefix anchors for the byte-exact neighbours; function size = next located start - this start.
Result (built vs image, delta=built-image, so NEGATIVE = image BIGGER):
  EmulateFallbackShim          built 0x3d0  image 0x414  -68  (start img0x1756b)  <- carries the +0x40
  CompareCsvTargetToBootLoader built 0x2f0  image 0x305  -21  (start img0x16d64)
  ParseCsvAndAddBootOption     built 0x403  image 0x416  -19  (start img0x17069)
  ReadFileToNewBuffer          built 0x255  image 0x259   -4  (start img0x15f35)
  GetFileInfo byte-exact start img0x15d0c (anchor). GetBootInfo/FindBootCsvWithinDirectory unlocated
  (no byte-exact caller + no unique prefix). KEY: the image is BIGGER than our build everywhere, and
  EmulateFallbackShim ALONE is +0x44 (68 bytes), ~= BdsDxe's whole +0x40 .text cascade. So
  EmulateFallbackShim is THE size carrier; the earlier "all deltas negative contradicting +0x40" was
  fnbyname auto-estimate error, NOT a real contradiction -- pinned ranges confirm the +0x40 direction.
  NEXT: run tools/fnarch.py on EmulateFallbackShim (spec EmulateFallbackShim:0x1756b:<n>) to hit a
  Google CL boundary -- needs the BdsDxe per-release .s cache populated (archmatrix over 46 releases;
  lane6 owns that infra, handed off). fnarch lives in main tools/ (copy into lane; resync misses it).

CORRECTION (lane3, same day, after lane1 flagged a sign contradiction): the caller-pinned size TABLE
ABOVE IS AN ARTIFACT -- do not use it. BdsDxe .text has NO int3 padding between functions, so the
"next located start" (prefix-anchor) overshot by a whole unlocated neighbour. TRUE EmulateFallbackShim
via retq->next-fn-prologue boundary = 0x1756b..0x1793d = 0x3d2 (275 insns), vs built 0x3d0 (277 insns)
= NEAR-EQUAL, +-2 bytes. EmulateFallbackShim is NOT the +0x40 carrier and has NO behaviour/body gap.
AUTHORITATIVE localization is SECTION SIZES of the two linked efis (built vs out/<snap>/diff/tgt):
  .text built 170176 vs 170112 = +0x40 ; .data built 98176 vs 98112 = +0x40 ; .reloc equal.
The .data +0x40 is NOT independent -- it is the CodeView-record zero-padding ripple downstream of the
.text +0x40 (verified earlier, [[bdsdxe-layout-cascade]]; 1 debug entry/53 relocs both sides). The
.text +0x40 is DISTRIBUTED across BdsDxe's non-exact functions (no single carrier), each a few bytes
from register-seating; it closes only as those functions reach byte-exact, NOT by chasing one function.
LESSON: with no int3 padding, size a function by retq->next-prologue (or rrdiff instruction counts),
never by prefix-anchor "next start"; and reconcile per-fn deltas against the whole-module SECTION size
before concluding direction (section sizes are intrinsic; raw file-offset byte-diff is all +0x40-shift
cascade and tells you nothing).

CLEAN BOUNDARY SIZES (lane3, funcorder placed-exact anchors, NO heuristics -- supersedes BOTH the bad
caller-pinned table AND the nearest-retq numbers). Method: funcorder.py pins every byte-EXACT function's
target start (t:0x..); a non-exact function ISOLATED between two placed exacts has image size =
next_exact_target_start - (prev_exact_target_start + prev_exact_size). Validated: GetFileInfo placed
EXACT; EmulateFallbackShim bracket = PvUefiQueryFallbackEmulation@0x1793d (matches the retq pin). All 6
FallbackEmulationLib fns are size-matched to +-10 bytes -- NONE carries the +0x40:
  FindBootCsvWithinDirectory 0x3c6 vs 0x3bc  +10 (ours biggest) ; GetBootInfo 0x317 vs 0x31d -6 ;
  ReadFileToNewBuffer 0x255 vs 0x259 -4 ; EmulateFallbackShim 0x3d0 vs 0x3d2 -2 ;
  CompareCsv+ParseCsv = an adjacent RUN (can't split w/o per-fn target starts), both ~0.99 rrdiff
  (ParseCsv 297/300 ~3 insns) so each +-a few bytes. The earlier "ParseCsv +166" was a nearest-retq
  artifact (caught an internal early-return retq) -- DEAD, ignore. WHOLE MODULE: BdsDxe has 39 non-exact
  fns >=20 insns; only 6 isolable, the other 33 are in adjacent RUNS. So there is NO single +0x40 carrier;
  the +0x40 is DISTRIBUTED across the 33 run-clustered fns (each a few bytes of register-seating), biggest
  isolated contributor anywhere = +10. It's a scoreboard metric that closes as the 39 reach byte-exact,
  not a localizable bug. To split the 33 runs you need per-fn target starts (calltargets only pins fns
  called by a byte-exact caller; an extended calltargets or lane2's liveness.py would unlock them).
  LESSON: size a non-exact fn ONLY via funcorder placed-exact brackets; nearest-retq and prefix-anchor
  both lie on multi-return / no-padding functions. GetFileInfo is the control (placed exact => delta 0).

EmulateFallbackShim LIVE-RANGE ANALYSIS (lane1's method; MS x64 ABI so callee-saved =
rbx,rbp,rsi,rdi,r12-r15, 8 regs). Ours pushes all 8; image pushes 5. The 3 EXTRA values ours keeps in
callee-saved regs (image spills to stack + reloads):
  rsi = Status, kept live across the CloseProtocol call (line 1129->1130 EFI_ERROR check after call).
  rbp = Handles base ptr, kept live top->Done for FreePool(Handles) + Handles[FoundIndex].
  r12/r13 = HOISTED loop-invariant constants: r12 = DEBUG format-string ptr (lea rip+0x12222=0x29880,
    the per-iteration "Processing file system %d" string); r13 = lea 0x68(%rsp) (&address-taken local
    passed to GetBootInfo). clang LICM-hoists both into callee-saved; the image re-materializes per
    iteration. No clean source lever to force the image's spill-and-reload of Status/Handles or to
    defeat the LICM hoist of the two address/string constants (can't make a loop-invariant address
    non-invariant without changing behaviour). Byte-exactness target (register seating), NOT a +0x40
    contributor (fn is size-neutral). Parked pending a new operator or hand restructure.

EMULATEFALLBACKSHIM reconstruction (lane5, 2026-12-25, MERGED G252, fork 60467f5335). EFS went 0.790 ->
own-size-exact (0x3d2) + rrdiff 0.938 via THREE behaviour-identical levers (all in G252, caller
PlatformBootManagerAfterConsole stays byte-exact):
1. CALLING-CONVENTION (the big one): EFS was declared `VOID EFIAPI EmulateFallbackShim` but the image's
   is PLAIN SysV. Diagnostic: the image preserves EXACTLY the SysV callee-saved set {rbx,rbp,r12,r13,r14,
   r15} (6 pushes) and uses rsi/rdi as caller-saved scratch; ours (EFIAPI=ms_abi) pushed 8 (+rsi,+rdi).
   When a function's push set matches one ABI's callee-saved set EXACTLY, that IS its convention -- not
   an allocator choice. Fix: drop EFIAPI from the .c def AND the .h decl together (VOID/no-arg/called-
   once/no-fn-ptr -> behaviour-identical; caller agrees via the header). Reusable: internal GCE helpers
   not declared EFIAPI compile SysV for the x86_64-linux target; if ours has EFIAPI and the image is
   SysV (or vice-versa), that's the lever. See [[crypt-instance-abi-levers]] (per-fn ABI via macros).
2. FOUNDINDEX precondition: image emits a cmp-to-(-1) + TWO cmovs for the FoundIndex update; ours one
   cmov (-0x6). Making the provably-true guard explicit -- `if (Found && CsvDir!=NULL && (FoundIndex ==
   -1))` where the earlier `if (Found && FoundIndex!=-1) goto Done` already forces FoundIndex==-1 --
   steers clang to the two-cmov form. Behaviour-identical (always-true added term). Lever: surface an
   implied condition to change cmov/branch selection.
3. BOOTINFO stack slot via DECL ORDER (lane3's rule): clang's escaped-local stack coloring follows
   declaration order of the WHOLE escaped set. Declaring `FALLBACK_BOOT_INFO BootInfo` FIRST placed it at
   frame slot 0x40 (= image; was 0x68). lane3 caveat: decl order only reorders a co-located SAME-TYPE
   PAIR (their relative slots), it does NOT relocate a block's base (set by the other locals).

PARKED residual (own-size unaffected): HandleCount at ours 0x48 / image 0x70 (LocateHandleBuffer
out-param + loop bound) + a 0-byte cmpq operand/condition swap. REFUTED levers: HandleCount decl pos
(2nd/last -> no lift or lower); inner-block SCOPE (lane1 idea) -> 0x40 lower, 0.924 worse. Read-count is
EQUAL (both read it twice: the DEBUG movl + the loop cmpq); it's pure LLVM stack-coloring heuristic order
(which object gets which slot) = parkable layout, same class as CompareCsv merge. CAVEAT that burned
time: a slot-map op-classifier that calls the memory operand of `cmpq %rREG, OFF(%rsp)` a WRITE is WRONG
(it's a read); it created a false "image reads once / ours twice" use-count asymmetry. Always treat the
rsp memory operand of cmp/test as a READ.
DENSITY-RULE LEVER (lane3, 2026-12-25, from CompareCsv) -- UNTRIED on EFS HandleCount, queued. The
stack-coloring is X86FrameLowering::orderFrameObjects (clang 4584a648): stable_sort frame objects by
density = static-use-count x size, END of list = SMALLEST sp offset. On a TIE (equal use-count AND
equal size) stable_sort preserves ALLOCA/DECL order, so the slot permutation is pure DECLARATION
ORDER: the local that must get the smallest offset must be declared LAST among the tied group. On
CompareCsv lane3's 3 escaped locals all tied (use 4, size 8) -> declaring LoaderInfo last made all 7
slot offsets match the image, no pin. FOR EFS HandleCount (ours 0x48 / image 0x70): census static
frame-index operand refs per slot in BOTH builds; if HandleCount ties with its neighbors on use-count
AND size, declare whichever var needs the image's smallest offset LAST. HandleCount read-count is
already known EQUAL (twice both sides), so if its size-group ties this is a decl-order fix, not a pin.
Try when revisiting EFS.
DECL-REORDER APPLIED (lane5, 2026-12-25, on pre-G255 baseline) -- lane3's rule WORKS, fixes the whole slot map pin-free, but EFS still non-exact. Declaring `UINTN HandleCount;` FIRST among the locals (before BootInfo) moved HandleCount 0x48->0x70 AND Sfs 0x50->0x48 -- the ENTIRE escaped-slot map now matches the image (Handles 0x38, BootInfo 0x40, Sfs 0x48, HandleCount 0x70, Found 0x37) plus the BootInfo-zero slots and the tail `callq *0x10(%rcx)` block. (The earlier "decl pos 2nd/last no effect" missed FIRST; FIRST = front of orderFrameObjects list = LARGEST offset, per lane3's END=smallest rule.) BUT masked diff shows 3 residual diffs REMAIN, all PRE-EXISTING (present in baseline too, not caused by the reorder): (1) PROLOGUE -- image `pushq %rbp; pushq %r15` (2 MORE callee-saved) that ours lacks = register SEATING (image keeps 2 loop-invariants in rbp/r15; ours spills/caller-saves); (2) BootInfo-zero ORDER (image descending 0x68/0x60/0x58/0x50 with `movq %rax,%rsi` interleaved vs ours); (3) loop cmpq swap (`cmpq %r15,0x70(%rsp); jbe` image vs `cmpq 0x70(%rsp),%r15; jae` ours). So lane3's rule is the right fix for the SLOT facet, but EFS won't flip until the prologue register-seating is also matched. Correcting the memory's old "only HandleCount slot + cmpq" -- the prologue rbp/r15 diff was always there. NOTE: must re-apply on the G255 baseline (6a69b2fc13, which touched this file for CompareCsv).
RE-CONFIRMED on G255 baseline (lane5, 2026-12-25, resynced 6a69b2fc13, non-exact 9): decl-reorder fixes the full slot map, EFS still non-exact (sim 0.874). cmpq-swap lever `for (Index=0; HandleCount>Index; Index++)` did NOT flip the compare (clang canonicalizes compare direction: still `cmpq 0x70(%rsp),%r15; jae` vs image `cmpq %r15,0x70(%rsp); jbe`). BootInfo-zero order still ascending (ours) vs descending (image), likely store-scheduling. The BLOCKER is residual #1: the PROLOGUE register-seating -- image `pushq %rbp; pushq %r15` (2 more callee-saved) holding 2 loop-invariants (DEBUG format ptr + a &local) that ours rematerializes caller-saved. To flip EFS would need those 2 pinned into rbp/r15, but given all 3 prior pin experiments (InstallQemu/FindBootCsv/IsCert) cascaded or missed, recommended HOLD over another pin cascade (reported to lane1, awaiting call). Decl-reorder reverted (code-shape, no flip) but documented as the faithful slot-map fix for when the prologue is solved.

*** EFS BYTE-EXACT (lane5, 2026-12-25, non-exact 9->8). The "prologue blocker" was a MIRAGE: my earlier masked diff windowed ours' EFS from 0x1756b (the IMAGE start) while ours' EFS actually starts 0x12 lower at 0x17559 (displacement), so difflib fabricated a fake "image pushes rbp+r15 extra." Ours' prologue is IDENTICAL to the image (pushq rbp/r15/r14/r13/r12/rbx; subq 0x78). With the slotmap patch, ours and image are BOTH 276 insns and differed in only TWO reorderings. THREE behaviour-identical (ours) levers flip it byte-exact:
  (1) SLOT MAP: declare `UINTN HandleCount;` FIRST among locals -> orderFrameObjects front = largest offset -> HandleCount 0x48->0x70, Sfs 0x50->0x48, all 5 escaped slots match image (lane3's density rule).
  (2) ZERO ORDER: reverse the 5 BootInfo NULL-inits to EfiDir,BootLoader,ArchCsv,BootCsv,CsvDir (descending) -> matches the image's descending `andq $0x0` stores (clang emits field stores in source order).
  (3) CMPQ: write the loop as `for (Index = 0; HandleCount > Index; Index++)` -> HandleCount as compare LHS -> image's `cmpq %r15,0x70(%rsp); jbe` operand order (vs our old `cmpq mem,%r15; jae`).
All three are in the working tree (git diff = 6/6 lines, EFS file only, no regressions, gate unchanged, differing bytes 120649->119425). COMMITTED G257 (SHA 4d6e2a0959, lane5-repro atop fork 6a69b2fc13, fncmp VERDICT EXACT re-confirmed built 978=image 978; non-exact 9->8, bytes 120649->119425; not pushed; notes/PATCHES.md left to lane1; G256 reserved for lane2).

BDSDXE .TEXT ORDER -> 574/574 (lane6, 2026-12-25, base G260 14d659457a). BdsDxe's sole order mover was
StrCaseCmp (FallbackEmulationLib.obj): image emits StrCaseCmp FIRST (t:0x15b58) then
FallbackEmulationEnabled (t:0x15bce); ours had FallbackEmulationEnabled first. BOTH are external-linkage
(no STATIC) so emission = DEFINITION order ([[external-linkage-emission-order.md]]). Fix: move StrCaseCmp's
definition (+ its doc comment) ABOVE FallbackEmulationEnabled + its `extern PvUefiFallbackEmulationSupported`
decl, line-neutrally (swap two adjacent blocks, identical line count; CRLF preserved via binary-mode
split/rejoin, file stays 1172 lines -- NO ASSERT/__LINE__ in either fn so bodies shift harmlessly).
Result: order 573/574->574/574, in-place 449->451 (both fns land), BdsDxe ndiff 76322->76191 (-131),
firmware differing bytes 163161->163030, functions-exact steady 579/582 (no regression). Faithful, no asm,
no pin -- a clean commit candidate. Method: `make build` (asmdiff alone reads the stale snapshot and will
NOT recompile) then funcorder.py tgt.s built.s map; an order fix shows as b: addr == t: addr.

PARSECSV 2-DIV ROOT (lane5, 2026-12-25, fresh-eyes on lane3's patch, tip 54758ac80b, ~7 builds + irlab). ParseCsvAndAddBootOption is SIZE-EXACT; lane3's held patch work/lane3/parsecsv-latch-2div.patch (`Ptr++, Index++` latch-order swap in the Dump loop) takes it 3-div -> 2-div. The 2 remaining are the MachineScheduler PLACEMENT of the LSR-synthesized negated-index IV `decl %r12d`: image latch `decl %r12d; incl %esi; addq $0x2,%rbx`, ours `addq $0x2,%rbx; incl %esi; decl %r12d` (the Dump loop `for(Index=0,Ptr=Line; *Ptr; Ptr++,Index++){ if((Index%10)==0) DEBUG("\n"); DEBUG("%c(0x%x)",(UINT8)*Ptr,*Ptr); }`). EXHAUSTED: (1) TYPE UINTN/INTN -> +0x5/23div WORSE (switches the image's unsigned 32-bit `divl` to divq/idivl; Index MUST be UINT32); (2) the `%10` is byte-identical to the image (`divl %ebp; imull $0xa; addl %r12d,%eax; je` negated-index form) so no %10-restructure is faithful; (3) loop bound identical (*Ptr null test); (4) init-order swap no-op; (5) increment order lane3's Ptr++,Index++=2 is best, Index++,Ptr++=3. irlab: the IR latch has only Ptr-gep + Index-add(i32) + `urem i32 %Index,10`; reordering them (Index-add first) via cc moved the addq to the middle (incl,addq,decl) but `decl %r12d` is LSR-synthesized during CODEGEN (not an IR instruction) so its FIRST-vs-LAST position is a pure scheduler latency/priority tie-break -- not IR- or source-reorderable. HOLD at 2-div (size-exact). Same unsteerable scheduler class as the other holds; lane3's patch is the landing point if lane1 wants the 3->2. LESSON: always window a non-exact fn by ITS OWN prologue address, not the image's -- a displacement offset makes difflib invent phantom prologue diffs ([[census-bounds-pitfall]]). efs-slotmap.patch superseded by the full 3-lever commit.
