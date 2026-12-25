---
name: tdxdxeentrypoint-consthoist-residual
description: "RESOLVED G233 (0.961->0.985, -1506): block-scoped asm-pinned local at each use breaks ConstantHoisting; general hoist-break lever (also IsCert): a whole-fn permutation can be caused by ONE hoisted constant"
metadata:
  type: project
  modified: 2026-12-25T02:47:32.058Z
---

UPDATE 2026-12-25: RESOLVED as G233 (lane3, pin from lane4). `{ UINT64 Sel = TD_FIELD_X2APIC_TOPOLOGY; __asm__ ("" : "+r" (Sel)); TdCallGce (..., Sel, ...); }` at both sites makes clang rematerialise inline like the image; reg-subs ~22 pairs -> ~6. Same lever on IsCertHashFoundInDbx (lane6, opaque EFI_ABORTED at a later use) cleared all liveness diffs. GENERAL RULE: before pinning a whole-function permutation, find the ONE extra value ours holds in a callee-saved reg (often a hoisted constant/address) and break the hoist at its uses. Remaining TdxDxe residual: Features0 reloaded from stack in image vs r15 in ours; movabs scheduling.

G186 target: TdxDxeEntryPoint (TdxDxe.c, inlines TdxDxeEnableTdFeatures at :634), 0.855,
the only non-exact fn in TdxDxe (125/126). funcmatch's "~0x4428" is a RED HERRING (a
different function); the real fn is at 0x467e in BOTH image and ours with a byte-identical
prologue (push r15,r14,r12,rsi,rdi,rbx; subq $0xa8). Aligned there it is ~a dozen real
insn diffs; the rest is branch-target offsets cascading, masked by funcmatch. NOT cold-split.

Root residual (subtle source/IR difference, not a wall): the TD_FIELD_X2APIC_TOPOLOGY field
selector is the 64-bit immediate -0x6effffffffffffe7 (0x9100000000000019), used at the two
TdCallGce(TDG_VM_RD, X2APIC_TOPOLOGY) sites (TdxDxe.c:484 reduced-VE branch, :506
topology-enum branch).
- IMAGE: re-materialises `movabsq $-0x6effffffffffffe7, %r8` at BOTH sites (0x49ad, 0x4ec7),
  both inline, identical.
- OURS: clang ConstantHoisting hoists ONE `movabsq ... %rsi` (0x4960) and reuses `movq
  %rsi, %r8`. Holding it live in a callee-saved reg forces the register permutation: Features0
  -> %r12 instead of %rdi, TD_RETURN_DATA buffer base -> %r15 instead of %r14. Those two
  "independent" diffs are symptoms of the one hoist.

Levers tried / ruled out:
- (a) volatile temp: adds a load the image lacks; const local folds back to the same
  immediate (lane1). Not pursued.
- (b) block-bias: the two uses are independent sibling if-branches (common dominator =
  entry), so DIAGNOSTIC swap of the two feature-enable blocks did NOT change the hoist (still
  1 movabsq). Reordering also changes host-observable TDCALL order (behaviour) and diverges
  from the image, so it is not keepable anyway. Reverted.
- lane4 earlier tried decl order: no effect.

lane1's 3 fresh levers REFUTED (lane6, 2026-12-25):
- (1) TdCallGce arg types: TdCallGce prototype (MdePkg BaseLib.h:4911) is all IN UINT64; the
  X2APIC selector is UINT64 Arg2 at both sites, no narrowing possible. Refuted.
- (3) TdxDxeEnableTdFeatures separate/non-inlined in the image: MOOT. Ours has no separate
  .text.TdxDxeEnableTdFeatures symbol (inlined into TdxDxeEntryPoint @0x467e, 0xbb1); image also
  inlines it (both sites in its TdxDxeEntryPoint, 0xa8 frame). STATIC, one call site (:634).
- (2) result handling -> block frequency: the TOPOLOGY_ENUM branch has the extra TDCS_CTL read
  (:519) the REDUCED_VE branch lacks, but that asymmetry is identical ours vs image. Not a diff.

Mechanism: clang ConstantHoisting picks the insertion point by BFI-weighted cost. The two uses share
the function-entry dominator; in the image entry-freq > the two cold feature-branch freqs so it
leaves a movabsq at each use; ours hoists one. The source difference that shifts that BFI estimate is
not identifiable without the vendor source. __builtin_expect hints would add code the image lacks.
PARKED (lane4/lane5/lane6 all parked; subtle source/IR difference, not a wall).

UPDATE (2026-12-25, source-only register-coloring levers, lane4):
Combined lane2's two halves on TdxDxeEntryPoint (the r14<->r15 coloring mirror of &SysReturnData
and the 4GiB const 0x100000000):
- CONST -> r15: `register UINTN Mmio64Limit __asm__ ("r15") = 0x100000000; __asm__("":"+r"(Mmio64Limit));`
  placed LINE-NEUTRAL by appending to the `if (PlatformInfo) {` line (so no INIT_PCDSET ASSERT __LINE__
  shift -> avoids lane2's 0.855->0.848). WORKS: const colors to r15 (movabs $0x100000000,%r15), matching
  the image. TdxDxe ndiff 3312->3278 (-34 clean), funcmatch stable 0.855. This half is a legit faithful
  improvement.
- &SysReturnData -> r14: NOT crackable with the register-var pin. Image: `leaq 0x78(%rsp),%r14` DIRECT +
  inline zero via r14 (6x andq $0x0,N(%r14)). Ours with `register TD_RETURN_DATA *Rd __asm__("r14") =
  &SysReturnData`: always `leaq 0x78(%rsp),%r15; mov %r15,%r14` (a COPY, +1 insn). Tried zeroing through
  Rd (`*Rd={0}`, drop `={0}`): zeroing moved to r14 but leaq STILL r15+copy (ndiff 3457, worse).
RESOLVED (mostly) -- G233 (lane3, merged, main 2f3f2a3): the UN-HOIST lever cracked the hoist that CAUSED
the permutation (lane1's IsCert insight). Wrap the X2APIC selector use at BOTH sites (TdxDxe.c:484,:506)
in a block-scoped pinned local: `{ UINT64 Sel = TD_FIELD_X2APIC_TOPOLOGY; __asm__("":"+r"(Sel));
TdStatus = TdCallGce(..., Sel, ...); }` -- line-neutral, forces clang to re-materialise movabsq at each
site inline as the image does, instead of hoisting one into a callee-saved reg. Plus lane4's const->r15
pin (Mmio64Limit). TdxDxe ndiff 3312->1806, TdxDxeEntryPoint 0.961->0.985, reg-subs ~22->~6 pairs. The
const-pin + un-hoist is the keepable faithful fix.
RESIDUAL (a) FIXED 2026-12-25 (lane3, -193, held pending commit): ONE LINE. The earlier claim here --
"the struct is overwritten by the X2APIC TdCalls between btls, so Features0 MUST be cached" -- was WRONG;
the X2APIC TdCallGce calls write ReturnData (the PARAM pointer), NOT SysReturnData, so SysReturnData is
stable. THE FIX (lane1's MS-ABI insight): the image uses a MIXED form -
  - CACHED local `Features0 = SysReturnData.Generic.Data[2]` for the first two tests REDUCED_VE(BIT30) +
    TOPOLOGY_ENUM(BIT20): a single `movq 0x88(%rsp),%rdi` then `btl $0x1e,%edi` ... 7 calls ... `btl $0x14,%edi`.
    rdi is CALLEE-SAVED in MS x64 ABI (rdi/rsi/rbx/rbp/r12-r15), so the image KEEPS Features0 in rdi across
    the intervening DebugPrintEnabled/TdCallGce calls -- deliberate cache, not CSE.
  - DIRECT struct read `SysReturnData.Generic.Data[2]` for the third test TOPOLOGY_READY(BIT1): `testb $0x2,0x88(%rsp)`.
So keep our ORIGINAL cached `Features0` for the first two uses (L482,L504) and change ONLY the third use
(L523) to read SysReturnData.Generic.Data[2] directly. Behaviour-identical, line-neutral. Net diff vs baseline
= 1 line. Result: all FOUR sites (0x4960 movq, 0x4968 btl $0x1e, 0x49ee btl $0x14, 0x5078 testb $0x2) now
BYTE-EXACT at the image addresses. TdxDxe ndiff 1806->1613, rrdiff 0.876->0.990 (793/801), funcmatch 0.876->0.880.
Patch: scratchpad tdx-features0.patch. (The old volatile/"+m" over-spill note stands as a SEPARATE wrong path.)
REMAINING ~8 insns (subtle source/IR differences, batched at -193; committed G240, TdxDxe.c only):
(1) x2 movabsq Sel (X2APIC selector) materialised EARLY in ours (right after SetMem64) vs LAST in image
(right before xorl %edx) - SIZE-NEUTRAL (TdCallGce at same addr 0x49bc both sides). Caused by the G233
un-hoist pin being a scheduling barrier; tried a statement-expression pin at the arg-eval position -> IDENTICAL
codegen, no move; removing the pin re-hoists. Same for lane4's 4GiB r15 pin.
(2) extra `pushq $0x40` (the +1 insn, explains the r15-push 801-vs-800): a TAIL-MERGE diff - L524 DEBUG_INFO
"TD guest topology enumeration support enabled" (fmt 0x69d5) needs `pushq $0x40; jmp 0x4955`; the IMAGE merges
that tail (0x50aa jmps to 0x522c which holds the shared pushq+jmp), OURS emits it inline at 0x50aa. Same clang
branch-folding heuristic as FindBootCsv/CompareCsv (see [[findbootcsv-pressure-divergence]]); DebugPrint trio
counts all EQUAL (28/28,31/31,20/20) so NOT an extra DEBUG site.
(3) 2-insn r14-vs-rdi coloring (&SysReturnData->r14, the leaf the register-var pin can't crack - leaq scratch+copy).
All three are subtle source/IR differences, not source-reachable from faithful levers. Plus (b) movabs scheduling: the re-materialised selector/4GiB movabs land a few slots earlier
in ours than the image (same insns, different position); pin-placement moves are fiddly + minor.
R15-OCCUPANT ANGLE TRIED (lane1's converse idea: occupy r15 across the btls so Features0 spills naturally):
moving the 4GiB const `register UINTN Mmio64Limit __asm__("r15")` decl EARLIER (to L477, before the btls)
so r15 stays occupied -> DOES NOT COMPILE (BaseTools error 7000 / F002): clang cannot reserve a fixed
register var across the intervening TDCALL function calls. So a whole-function-spanning register-var pin
is not usable; the pin only works at/near the value's single use (lane4's const->r15 at the PlatformInfo
block, which is why it's there). Features0-in-r15-vs-spilled stays a subtle source/IR difference; parked.
LEVER IF ANYONE RETURNS (lane1, G154 lesson): `testb $0x2,0x88(%rsp)` reading Features0 straight from
memory + reloads after calls is the SIGNATURE OF AN OUT-POINTER -- a local whose ADDRESS was passed to a
call (an OUT param, e.g. a helper filling &Features0, or a TdCall output pointer) -- NOT a spilled value.
That is DIFFERENT from volatile/"+m" (which over-spill). The real lever: check whether the image obtains
Features0 through an OUT pointer (does the TDG_SYS_RD TdCall write Features0 via a pointer, and does our
source instead read it into a cached local?). If so, passing/reading it by address ([[local-var-type-narrows-global-read]]
/ G154 class) colors it to memory as the image does. Not done. LESSON:
a memory/volatile pin to FORCE a spill usually regresses (adds more memory ops than the image's single
spill); it only helps when the image genuinely spills AND the pin matches that one site (Pkcs7 worked, this
did not).

KEY QUIRK: a local-register-var + asm-operand pins the VALUE's register but does NOT control the
destination register of the instruction that COMPUTES it (here leaq). clang's RA computes &SysReturnData
into its preferred scratch (r15) then copies to the constrained r14. So `register X __asm__("rNN")` can
flip a CONSTANT (movabs targets rNN directly - const->r15 proven) but NOT a computed address/leaq
(gets scratch+copy). The &SysReturnData->r14 half needs a lever that colors the leaq destination, which
this construct lacks. PARKED (that half). Const-pin (-34) held in tree pending lane1 commit-or-continue.
