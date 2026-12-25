---
name: tdxdxeentrypoint-parked
description: BYTE-EXACT reachable -- the final 2 "rdi/r14 coloring" bytes are NOT a register tie; they are a BEHAVIOUR diff (image's L518-519 topology block reads TD_FIELD_TDCS_CTL into SysReturnData, ours into ReturnData). Fix = use &SysReturnData at L518-519 (fncmp EXACT). Behaviour change -> cleared lane.
metadata:
  type: project
  modified: 2026-12-25T15:41:41.159Z
---

*** BYTE-EXACT, COMMITTED G260 (f8e6b5caa2) -- the "rdi/r14 coloring tie" was a BEHAVIOUR DIFF (lane3, 2026-12-25) ***
Everything below that calls the last 2 bytes a "pure greedy register coloring tie-break, both registers
hold &ReturnData, no source lever" is WRONG. PROOF: changing the SOURCE buffer at L518-519 from
ReturnData to &SysReturnData builds BYTE-EXACT (fncmp VERDICT EXACT, +0x0) -- impossible if r14 held
&ReturnData. At 0x4f0b r14 = 0x78(%rsp) = &SysReturnData, rdi = 0x48(%rsp) = &ReturnData: DIFFERENT
pointers. The image's third topology block reads TD_FIELD_TDCS_CTL into SysReturnData and the
`(SysReturnData.Generic.Data[2] & TD_FEATURES0_TOPOLOGY_READY)` check reads that re-read TDCS_CTL value;
our source read TDCS_CTL into ReturnData (discarded) and checked the STALE Features0 word. FIX (2 lines,
L518-519): `SetMem64(&SysReturnData,...); TdCallGce(...,TD_FIELD_TDCS_CTL,...,&SysReturnData);`. TdxDxe
now IDENTICAL; non-exact 7->6. LESSON: when fncmp shows only a register-field byte diff on a pointer
arg, CHECK THE TWO REGISTERS' VALUES (leaq sources) before concluding "coloring tie" -- if they differ,
it's a wrong-buffer BEHAVIOUR bug, not regalloc; the byte-exact test settles it. Pins cascaded for
lane6 precisely because the real answer was a different variable, not a recolor of the same one.
See [[escaped-struct-vs-cached-local]].

TdxDxe sole non-exact = TdxDxeEntryPoint. TdxDxeEnableTdFeatures is STATIC, inlined into it
(TdxDxe.c ~L460-535, GCE reconstruction). Object-mates (TdxMemoryAccept, SetMmioSharedBit,
GetResourceDescriptor) are all EXACT => toolchain/flags/types proven; residual is our SOURCE vs the
image's, in the reconstructed helper.

KEY (2026-12-25, supersedes the old "parked at 0.855 / cold-split" framing): the shipped state carries
three `(ours)` asm pins (two X2APIC-selector un-hoists at L484/506, one `register __asm__("r15")`
Mmio64Limit pin at L705). Measuring PIN-FREE (all three removed) flips the picture:
- PINNED (shipped): own-size +0x2, rrdiff 0.990, TdxDxe ndiff 1613. BEST state.
- PIN-FREE: own-size +0x0 (BYTE-SIZE EXACT, 0xbb5==0xbb5), rrdiff 0.963, ndiff 1837.
So the +0x2 is a PIN ARTIFACT, not an image fact. The pins trade +2 bytes to suppress a register
permutation.

The residual is TWO allocation TIE-BREAKS with IDENTICAL liveness (NOT a cold-split, NOT a
missing/extra construct, NOT the G244 "extra live value" pattern — both builds have the same
callee-saved value set, same live ranges; only the register assignment differs):
- r14<->r15 between {SysReturnData ptr @0x78(rsp), Mmio64Limit const 0x100000000}. Image:
  SysReturnData=r14, const=r15. Ours pin-free: SysReturnData=r15, const=r14. Const materialised at the
  SAME point both sides (img 0x4b08 / ours 0x4b0d), same range.
- rsi<->rdi between {TdReturnData ptr @0x48(rsp), ...}. Image rsi, ours rdi.
The L705 pin forces Mmio64Limit->r15 => cascades SysReturnData->r14 (image match); the selector pins
fix the rsi/rdi cascade. That is why pinned hits 0.990/1613.

Line-665 `TdCall(TDCALL_TDINFO,...,&TdReturnData)` reuses the SAME slot 0x48(rsp) as the helper's
TdCallGce in BOTH image and ours (image TDINFO = leaf 1 at 0x4a65, buffer 0x48) — NOT a separate
local, so no separate-local lever.

Levers tried on the pin-free base, all REGRESS or NO-OP (so the helper structure already matches the
image): C1 hoist SetMem64(ReturnData)/reverse address-take order -> 2404 (image does NOT hoist the
zeroing); C2 cache the in-place SysReturnData re-read at the topology-ready check -> 3312 (image KEEPS
it live, reads in place, as we do); C4 widen Mmio64Limit to function scope -> NO-OP (clang -Oz sinks
to the same materialisation point). No faithful non-pin source form resolves a pure reg tie-break.

UPDATE 2026-12-25 (lane6, beats the old "1613 near-optimal"): moving the L705 Mmio64Limit decl+pin
OUT of the `if (PlatformInfo)` block to BEFORE the gBS CreateEvent/RegisterProtocolNotify calls
(line-neutral: put it on the comment line above CreateEvent, leave `(void)Mmio64Limit;` at the old
site) hoists the r15 materialisation above BOTH gBS calls, as the IMAGE does. The IR shows our pin is
a SINGLE `%332 = asm "={r15}"(i64 4294967296)` used at both GetResourceDescriptor calls (the shared-r15
form the image has); only the POSITION differed. Result: pinned ndiff 1613->1547 (-66), divergent
139->125, module matching 8456->8457, own-size STILL +0x2, behaviour identical. So 1613 was NOT optimal.
Remaining residuals after the hoist: (a) X2APIC-selector (0x9100000000000019) movabsq arg-order
(Sel->r8 vs rcx-first) at the two L484/506 pins -- MachineScheduler call-arg order; (b) an rdi/r14
coloring at fncmp insn 593/596; (c) the cold-block TOPOLOGY_ENUM split (fncmp 683/693: image jmp 0x522c
outlined tail vs our inline pushq $0x40) -- this IS the +0x2. PRECISE mechanism (lane6 disasm): at 0x50aa the image emits a single `jmp 0x522c`
(5B) to a SHARED DEBUG_INFO epilogue; we inline `pushq $0x40; jmp 0x4955` (7B). The un-shared
`pushq $0x40` = the 2 bytes. The image TAIL-MERGES the two `DEBUG((DEBUG_INFO,"...enabled\n"))`
epilogues (L494 reduced-VE + L524 topology) into one shared `pushq $0x40; jmp DebugPrint`; OURS
cannot merge because our two sites jmp to DIFFERENT continuations (0x4955 vs 0x49e8). So it is a
BranchFolder TAIL-MERGE, not a block-placement-ORDER issue -> the IsCert __builtin_expect lever does
not surgically apply. Edge sweep (one build each, expect(cond,0)): L523 TOPOLOGY_READY -> +0x2/550
divergent (reshuffle); L504 TOPOLOGY_ENUM -> -0x6/235 (over-outlines whole block, 8B past exact);
L482 REDUCED_VE -> worse/568. All coarse; none shares the single pushq. Consistent with
[[tailmerge-is-layout-noise]]. The +2 is NOT a register residual, so a pin does not obviously fix it
(lane1 gates pins on "placement flips + register residual" -- neither holds here). HELD in lane6 tree
(hoist improvement 1547, not a flip); reported to lane1.

*** SOLVED 2026-12-25 (lane6) -- BEHAVIORAL RECONSTRUCTION ***
Decode of the image hot path proved the un-mergeable tail has a SOURCE cause, not layout noise:
in the IMAGE, reduced-VE ENABLE SUCCESS (0x520d) jmps to 0x49f8 = the HELPER RETURN, skipping the
topology-enum block entirely. All OTHER reduced-VE outcomes (bit-not-set/RD-fail/Data[2]==0/WR-fail
warns) fall through to the topology test (0x49ee). So the image's TdxDxeEnableTdFeatures RETURNS after
`DEBUG((DEBUG_INFO,"Reduced VE support enabled"))` -- it does NOT run topology-enum when reduced-VE
enabled OK. Our reconstruction fell through to topology (if/if), a different continuation, which is why
the two "...enabled" DEBUG_INFO epilogues could not tail-merge and we carried +0x2.
FIX (line-neutral, appended to L494): `DEBUG((DEBUG_INFO,"Reduced VE support enabled\n")); return;`
RESULT: own-size +0x2 -> +0x0 (2997==2997, byte-size EXACT), divergent 125 -> 11, module built-insn
count now == target 8465. This is a BEHAVIOR reconstruction (lands per the rule): the byte-size-exact
flip is overwhelming proof the GCE image source has exactly this early return. SECURITY NOTE: real GCE
firmware skips topology-enum TDCALLs when reduced-VE enables successfully -- faithful, matches image.
The 11 remaining are pure codegen (no size delta): (a) Sel=0x9100000000000019 movabsq arg-order
(ours emits movabsq->r8 BEFORE `andq;pushq$7;popq rcx`, image AFTER) at the two L484/506 pins --
MachineScheduler call-arg order; (b) rdi/r14 coloring of ReturnData ptr at L518 topology SetMem64
(0x4f0b/0x4f16: ours rdi, image r14); (c) je target at 0x5080 (L523 TOPOLOGY_READY test: ours
0x49f8, image 0x492f). lane1/user cleared pins for register-choice/const-materialisation residuals.

*** G254 COMMITTED (b2cbe79768, merged fork 21fa17098e). POST-G254 work (lane6, uncommitted) ***
Chasing the 11 residuals to byte-IDENTICAL:
1. Removed BOTH Sel `__asm__ "+r"` barriers (L484/506) -- they were for the OLD structure's r14/r15
   permutation; with the early-return structure they now CAUSED the movabsq-first arg-order. Barrier-free
   `TdCallGce(VM_RD,0,TD_FIELD_X2APIC_TOPOLOGY,0,0,ReturnData)`: 11 -> 3 divergent.
2. Combined-condition on the TDCS readiness check (behavioural reconstruction, faithful, byte-proven):
   `if ((TdStatus==0) && (SysReturnData...&TOPOLOGY_READY)) { DEBUG_INFO "enabled"; } else { if(TdStatus)
   DEBUG_WARN "read TDCS"; DEBUG_WARN "Failed to enable topology"; }`. The image prints the "Failed to
   enable topology" warn when NOT ready (shares the 0x492f block with the read-fail path); our old
   `else if(ready){info}` (no else) returned instead. Fixed the je-target (0x5080). 3 -> 2 divergent.
   (An earlier plain `else{warn}` form REGRESSED to +0x4/127 -- the combined condition is the right form.)
RESULT: own-size +0x0, TdxDxe module ndiff 1613 -> 4, only 2 divergent = rdi/r14 coloring of the
ReturnData (0x48rsp) pointer at L518 SetMem64 (0x4f0b movq rdi vs r14; 0x4f16 store). Image threads r14
through SysReturnData (0x78rsp, early SYS_RD) THEN reuses r14 for ReturnData at the topology block
(non-overlapping liveness, mid-block rdi->r14 switch). A single `register __asm__("r14")` pin on
ReturnData CASCADES (evicts SysReturnData to r12, +0xa/237). The TWO-pin r14 reuse (SysReturnData
early + ReturnData late, both block-scoped G233 form) was TRIED and REGRESSED WORSE (+0xd/639): the
asm pins reserve r14 too aggressively -- SysReturnData's ={0} zeroing at the declaration still evicts
to r12, so clang will not reuse r14 across the two non-overlapping lifetimes the way the image does.
So the rdi/r14 colouring is NOT reachable via pins without cascade; it is the one benign residual.

COMMITTED: G254 (b2cbe79768, early return + hoist) and G258 (9c1c0e6400, combined-condition readiness
check + Sel barriers removed). TdxDxe module ndiff 1613 -> 4, byte-size-exact, 125/126 fns exact,
4 bytes off IDENTICAL. Non-exact fn count still 10 (counts until byte-identical). The last 2 bytes
(rdi/r14) left as the sole residual.

rdi/r14 EXHAUSTED (3 approaches, all fail): single r14 pin on ReturnData -> cascade (+0xa/237);
two-pin SysReturnData-early + ReturnData-late -> worse (+0xd/639, asm pins reserve r14 too hard);
single `TD_RETURN_DATA *Rd` reused for SYS_RD buffer then L518 buffer (pin-free, line-neutral) -> NO-OP
(clang SSA-renames the two Rd assignments, colors the L518 one rdi independently). SysReturnData side
already colors r14 naturally; only ReturnData at L518 is the greedy tie-break (rdi ours vs r14 image),
both callee-saved, not steerable from source without disturbing the now-exact surroundings. ndiff-4 is
OPEN for TdxDxeEntryPoint (not a floor). irlab definition-reorder instrument pass DONE (lane6-rooted
copy of irlab.py+variants.py+fnbyname.py+extract-modules.py now in work/lane6/tools; roundtrip FAITHFUL
2997B RAW=EXACT on G258). Finding: ReturnData is an ALLOCA (%5 = alloca TD_RETURN_DATA) referenced
directly; its L518 address is materialised by `LEA64r %stack.N` and the rdi-vs-r14 is a greedy
live-range-SPLIT recolor (same reg at L505, split at L518). BB245 is a dependent chain
(SetMem64(%5)->TdCallGce(%5)->icmp) with NO independent instructions to reorder, and the only IR handle
that would change its vreg ordering -- the alloca DECLARATION order -- changes stack offsets (0x48 vs
0x78) and regresses every displacement. So the IR-definition-reorder lever has no clean handle for this
alloca-address recolor; it would need MIR-level vreg reordering irlab does not do. OPEN/held at ndiff-4
absent a non-local lever; the 2 bytes are register names only.

ORDER-DIFF HYPOTHESIS REFUTED (lane6, 2026-12-25, lane1 ask, decode-only, no build). Compared the topology
block disasm ours vs image (0x4e9c-0x4f3f): BYTE-IDENTICAL except the 2 divergent insns at 0x4f0b
(`movq %rdi,%rcx` vs `movq %r14,%rcx`) and 0x4f16 (`movq %rdi,0x28(%rsp)` vs `movq %r14,0x28(%rsp)`).
Same calls/branches/DEBUG-warn order, same `movabsq TDCS_CTL,%rsi` hoist at block top (0x4e9c), same
`leaq 0x48(%rsp),%rdi` for &ReturnData at L505 (0x4ea6), same Sel read + VM_WR. Traced every %r14
write/use 0x467e->L518 in both: IDENTICAL (writes 0x47a2, 0x48c8, 0x48ea spill->0x20, 0x4b19, 0x4e62
popq); image differs ONLY by the 2 extra r14 USES at L518. So r14 holds the same value at L518 in both;
image uses it correctly as &ReturnData => OURS holds &ReturnData in r14 there too AND still in rdi (0x4ea6
leaq, used at L505/506 in both). At L518 BOTH registers hold &ReturnData; image colors from r14, ours
from rdi. Pure terminal greedy coloring tie-break, NO structural/order cause. The function is one
greedy coin-flip from byte-identical with the whole surrounding block byte-exact; any source change that
tips the coloring also perturbs the byte-exact surroundings (all prior pin/pointer attempts cascaded).
No order lever exists. OPEN but no known source lever.

NARROWEST PIN TESTED + CLOSED (lane6, 2026-12-25, lane1 idea, 2 builds). Tight `{ }` block around
EXACTLY L518/L519 (not over ReturnData's life): (1) NO barrier (`register *Rd14 __asm__("r14") =
ReturnData; SetMem64(Rd14,...); TdCallGce(...,Rd14);`) = NO-OP, still rdi -- clang treats the
register-asm binding as an ignorable hint for non-asm-operand uses and coalesces Rd14 back to
ReturnData's rdi. (2) + `__asm__("":"+r"(Rd14))` barrier to force r14 = CASCADE +0xa/237 (SysReturnData
leaq->r12 at 0x48c8), identical to the wider pin; the tight scope does NOT help because the hard pin
reserves r14 and clang evicts SysReturnData from its earlier r14 use. The image's r14 REUSE
(SysReturnData early THEN ReturnData late, same phys reg, non-overlapping) is NOT expressible as a
source pin. Pin angle closed from the narrowest form. CONFIRMED OPEN, no source lever; ndiff-4 stands.

ONE-R14-VARIABLE TWO-PHASE TESTED + CLOSED (lane6, 2026-12-25, lane1 idea, 1 build). `register
TD_RETURN_DATA *R14 __asm__("r14");` declared with locals, `R14=&SysReturnData; "+r"(R14);` at SYS_RD,
`R14=ReturnData; "+r"(R14);` at L518/519, R14 used for both calls. CASCADE +0xd/639, IDENTICAL to the
two-variable two-pin. ROOT CAUSE (now precise): the image's single `leaq 0x78,%r14` serves THREE r14
uses -- (1) the SysReturnData `{0}` zeroing (`andq $0,N(%r14)` stores 0x48cd-0x48e6, compiler-generated
init), (2) SYS_RD, (3) ReturnData at L518. A source pin binds R14 at the SYS_RD and L518 USES but CANNOT
cover use (1) (the `{0}` init is compiler-generated, not a routable statement), so clang materialises
&SysReturnData a 2nd time in r12 for the zeroing = the cascade. One vs two variables makes no difference.
ALL source forms now recorded CLOSED: no-barrier pin (ignored->rdi), barrier pin wide & narrow (cascade),
single-pointer no-pin (coalesce->rdi no-op), one-r14-var two-phase (cascade). ONLY untried: replace
`TD_RETURN_DATA SysReturnData={0};` with `R14=&SysReturnData; ZeroMem(R14,...)` so the pin covers the
zeroing -- risks diverging the byte-exact andq zeroing (ZeroMem may not inline to 6 andq-stores). OPEN;
awaiting lane2's upgraded varbeam. ndiff-4 stands.

ZEROING-ROUTE TESTED + CLOSED (lane6, 2026-12-25, lane1 idea, 1 build). Replaced `{0}` with
`SysReturnData;` (no init) + `R14=&SysReturnData; "+r"(R14); SetMem64(R14,sizeof(*R14),0); TdCall(...,R14);`
+ the L518 R14 reuse. NOT exact: own-size -0x8/236. KEY: `SetMem64` does NOT inline to andq -- it is a
`callq SetMem64` in BOTH image and ours (topology L505/L518 too). The image's andq zeroing at 0x48cd is
the `{0}` INITIALIZER (clang init-codegen inlines small struct-zero to 6 andq-stores), NOT a SetMem64
call. So replacing `{0}` with SetMem64 turned inlined-andq into a call (-8, divergent). The `{0}` init's
andq-zeroing base register is clang's OWN choice and the init precedes any statement where a pin could
bind R14, so the 3rd r14 use is genuinely unpinnable. ALL pin/pointer forms now EXHAUSTED + recorded.
TdxDxeEntryPoint OPEN, no source lever; ndiff-4 (byte-size-exact, 2 register-name bytes) is the state.
Awaiting lane2's upgraded varbeam (weights-capable / MIR reorder) to try next.

STRUCT-ASSIGN ZEROING TESTED + CLOSED (lane6, 2026-12-25, lane1, 2 builds) -- CLOSEST form, still not
exact. `*R14 = (TD_RETURN_DATA){0}` (struct-store through the pinned r14 var) DID inline to
`andq $0,N(%r14)` -- so the zeroing CAN go through r14, matching the image's form. BUT: (WITH `"+r"`
barrier) clang emits `leaq 0x78,%r12; movq %r12,%r14` (a COPY) where the image has a direct
`leaq 0x78,%r14`; the barrier routes the value through r14 via a copy, pulling in r12 -> cascade +0x7/639.
(WITHOUT barrier) the register binding is ignored -> baseline +0x0/2-divergent (L518 rdi). The residual
gap is now a SINGLE instruction: image's direct `leaq->r14` vs our barrier-inserted `leaq->r12;mov->r14`.
No source pin yields a direct leaq-into-a-reused-register: no-barrier ignored, barrier copies. EVERY
source form exhausted. The fix needs MIR-level control (the direct-leaq-to-r14 + 3-use reuse), i.e. the
upgraded varbeam. ndiff-4 holds.

TIED-INPUT ASM TESTED + CLOSED (lane6, 2026-12-25, lane1 idea, 1 build). `__asm__("":"=r"(R14):"0"(&SysReturnData))`
(input tied to the r14-bound output) + `*R14=(TD_RETURN_DATA){0}` + L518 tied form. NOT exact: +0x2/638.
The struct-zero DID go through r14 (andq $0,N(%r14)), but clang STILL emits `leaq 0x78,%r12; movq %r12,%r14`
(a copy) vs the image's direct `leaq 0x78,%r14` -- even a tied operand computes the address into a scratch
reg then copies into the asm output reg, pulling r12 into the alloc -> cascade. Open (common to all
forms): clang materialises the address into a scratch register then copies; no direct-lea form found. ALL ASM FORMS EXHAUSTED: no-barrier(ignored->rdi), barrier wide/narrow(cascade), single-ptr
(coalesce->rdi), one-r14-var two-phase(cascade), struct-assign(+0x7, andq-thru-r14 but leaq->r12 copy),
tied-input(+0x2, same copy). TdxDxeEntryPoint needs MIR-level register-assignment control (upgraded
varbeam); no source/asm lever. CONCLUSIVELY OPEN at ndiff-4 (byte-size-exact, 2 register-name bytes).

VARBEAM AUTOMATED SEARCH DONE + CLOSED (lane6, 2026-12-25, upgraded main 3cd74be, beam 4 gens 3,
--source-func TdxDxeEnableTdFeatures, VARIANTS_ROOT=lane6). 28 operators (19 safe): asmpin, commute,
declswap, statement-reorder (rw), regpinp. NO bytes-exact hit. Best = commute.1251 (`if (0 != TdStatus)`)
= byte-SIZE-exact only, sim 0.998, == our current G258 state (not a flip). regpinp.ReturnData.r14 ->
-7/27-divergent cascade (matches manual). gen2 no improvement -> early stop. So the AUTOMATED operator
search (statement/decl reorders around SYS_RD+topology, asm pins, reg pins, commutes) confirms the manual
conclusion: no source/asm operator flips it. The 2 register-name bytes are a greedy register-assignment
outcome needing MIR-level control. TdxDxeEntryPoint DONE for source/asm/varbeam -- OPEN at ndiff-4.

STATUS: pins STAY (lane1 rule: pins come out only WITH a faithful change that beats 1613, as one
behaviour/structure reconstruction commit). The hoist above BEATS 1613 at 1547 while KEEPING pins.
HELD. Full ledger (with the two reference points + C1/C2/C4 rows + the tie-break diagnosis) at
work/lane4/notes/dossiers/TdxDxe-TdxDxeEntryPoint.ledger.md. See [[asm-pin-unlocks-register-hints]],
[[escaped-struct-vs-cached-local]], [[no-regalloc-defeat-framing]].
