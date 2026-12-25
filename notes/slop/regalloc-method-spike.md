# G82 method spike: "only registers/stack-slots differ" functions

Target: `SetMemorySharedOrPrivate` (OvmfPkg/Library/BaseMemEncryptTdxLib/MemoryEncryption.c),
which inlines `SetOrClearSharedBit` and blocks IoMmuDxe/TdxDxe (also appears in
PlatformPei/SecurityStubDxe). lane4 owns the decode; this is the method study lane1 asked for.

## What the image and our build already share (lane4 decode + confirmed here)

Our build of `SetMemorySharedOrPrivate`:
- 477 instructions  -- same as the image.
- frame `subq $0x118,%rsp`  -- same as the image.
- prologue pushes exactly `r15 r14 r13 r12 rsi rdi rbp rbx` (8 CSRs)  -- same set the image saves.

So structurally we already match. The entire residual is:
1. a permutation of which CSR holds which value -- image `Mode->esi, Cr3Base->rdi`;
   ours `Mode->edi, Cr3Base->rbx`;
2. a uniform +8 stack-slot offset on the locals.

## Hypothesis under test (lane1)

The pinned clang snapshot is Google's exact compiler (90 modules byte-identical prove it), so
register and stack-slot choices are a *deterministic function of the optimized IR*. Any residual
means the IR fed to the greedy allocator / PrologEpilogInserter differs. CONFIRMED, with a sharper
corollary below.

## Method / tooling

`tools/irspike.sh <LIB> <OBJ> <FUNC>` (runs in the build container): pulls the module's exact
recipe from its generated GNUmakefile (no hardcoded flags -> no drift) and emits, per function:
- `<OBJ>.ll`  -- optimized LLVM IR (post-inline): alloca order, arg->vreg copies, first uses;
- `<OBJ>.mir` -- MachineIR right before `greedy` regalloc: live-ins, CSR copies, frame objects;
- `<OBJ>.dis` -- our codegen disassembly;
- `cc.txt`    -- the exact compile command, for provenance.

The Chromium prebuilt has no `opt`/`llc` and is a release (no-asserts) build, so `-debug-only=`
is unavailable; `-print-before=greedy` / `-print-after-all` / `-emit-llvm` all work and are enough.

## Findings

IR facts for this function:
- args copied in as `%90=r9d(Mode)  %12=r8(Length)  %13=rdx(PhysicalAddress)  %9=rcx(Cr3Base)`;
  our allocation lands `%9->rbx %13->r12 %12->rbp %90->edi`.
- the 3 `alloca [5 x i64]` frame objects are `LevelSize/LevelMask/LevelShift` (lines 303-305),
  from an inlined page-table-pool-protection helper. The +8 residual is these slots' offsets.

Negative result (the key method output): **source declaration order is NOT a lever.**
Reordering the three array declarations (303-305) in any permutation produced *byte-identical*
codegen (prologue, 477 insns, 0x118 frame all unchanged). LLVM canonicalizes alloca/stack-object
order after SROA and in stack-slot coloring, independent of C declaration order. So the "+8 slot
shift" cannot be chased by shuffling local decls.

The CSR permutation is driven by arg live ranges (interference + spill weight), which are fixed by
the function's control/data flow. Moving it would require reordering *semantically meaningful*
statements (e.g. when Cr3Base vs Mode is first/last used) -- not allowed, since reconstruction must
stay faithful to source behavior, and lane4's `varsearch` over value-neutral perturbations already
found nothing.

## Conclusion (recipe + classification guidance)

There is **no reliable IR-to-source recipe** that flips this class of residual: the register/slot
assignment is a deterministic allocator output, and the only source knobs that move it either
(a) don't (declaration order, canonicalized away) or (b) change behavior (statement order).

Recommended handling for the parked "registers/slots differ" functions:
1. Use `irspike.sh` to confirm the structural match: same instruction count, same frame size, same
   CSR push-set. When those three hold and only register *naming* and a uniform slot offset differ,
   the function is semantically identical and the difference is **regalloc-cosmetic**.
2. Classify such functions as **equivalent (regalloc-cosmetic)**, not as byte-exact targets, per the
   coverage-over-byte-grind policy. Byte-exactness here is not reachable from readable C.
3. Only when `irspike.sh` shows a *structural* MIR difference (different vreg live ranges, extra/
   missing stack object, different CSR set, different instruction count) is there a real source
   delta worth hunting -- and then the IR dump localizes it directly, far cheaper than disasm
   byte-grinding.

Artifacts: `out/spike/MemoryEncryption.SetMemorySharedOrPrivate/` (ll, mir, dis, cc.txt);
variant experiment sources in `out/spike/variants/`.
