---
name: source-only-codegen-steering
description: User rule - steer codegen ONLY from source (no compiler codegen-flag/toolchain changes); allowed levers and the -D-macro exception
metadata:
  type: feedback
  modified: 2026-12-25T01:09:41.012Z
---

User direction (relayed via lane1-coord): to crack register-seating / codegen residuals, steer codegen
ONLY from the source, labelled "(ours)". The forbidden thing is changing compiler CODEGEN FLAGS or the
toolchain -- optimisation level and -mllvm options. Per-instance -D PREPROCESSOR macros are source
configuration and remain fine (e.g. B94 PvUefiTdxMemEncryptLib, G206 QemuFwCfgDxePvUefiTdxLib's
-DMemEncryptTdxIsEnabled=PvUefiTdxEnabled, the PVUEFI_* ABI macros). So G206 et al. are NOT affected.

**Why:** the reproduction must build with GCE's real toolchain config; faking codegen via flags isn't
faithful, but writing source the way GCE wrote it (including codegen hints) is.

**How to apply:** allowed source-level levers for register seating / spill / induction / inlining:
- `volatile` locals (force a spill / a kept slot, e.g. volatile BufferSize for FindBootCsvWithinDirectory).
- empty inline asm pins/barriers: `asm ("" : "+r" (x));` to pin x in a reg across a point (e.g. pin
  Status into a callee-saved reg for GetBootInfo), `asm volatile ("" ::: "memory");` as a barrier.
  Emits NO instructions. GOTCHA: a standalone asm statement ADDS a line -> not line-neutral; append it
  to the SAME physical line as the statement it pins so it's safe for assert-bearing modules.
- `__builtin_expect` / cold attributes (steer block placement / branch layout).
- `__attribute__((noinline))` / `always_inline` (steer out-of-line vs inline, cf. [[oz-inlining-linkage-lever]]).
- symbol-ordering files via tools/gen-symorder.py (link-order, NOT a source edit; generalized on main:
  --section .text|.data|.bss --order sym1,sym2,... --tag; reorders a contiguous run in place).

lane5 is adding the first four as varsearch.py operators (behavior-faithful => safe=True); varsearch.py is
lane3's, so lane3 holds the operator contract (line_neutral/source_diff/.safe, balance + same-line-asm
guards). mut_emptyasm_reg folded (G187, lane5). See [[fallback-emulation-levers]],
[[no-regalloc-defeat-framing]] (still describe residuals as source/IR diffs, now with these concrete levers).

REGISTER-VAR PIN -- what it can and can't do (lane3, GetBootInfo/FindBootCsv trials):
- WORKS for a long-lived VALUE the image keeps in a specific physical reg: `register T x __asm__ ("r14");
  x = <first def>; __asm__ ("" : "+r" (x));` at the value's natural first definition. GetBootInfo Status:
  0.722 -> 0.805, Status now seated in r14 (`movabsq EFI_INVALID_PARAMETER,%r14` matches). Combine with the
  image's merged null-check (operand order + `return Status`, not the literal). lane2/lane4/lane6 validated
  the same on BuildNonHostInfo/TdxDxe. Behaviour-neutral.
- DOES NOT work for an ADDRESS-OF-LOCAL: pinning `register T **p __asm__("r12") = &Local;` is a NO-OP --
  clang folds &Local to a constant and ignores the register var (GetBootInfo &Root: identical bytes).
  So you cannot force the image's "keep &X in a callee-saved reg" coloring this way; that stays a residual.
- A WHOLE callee-saved PERMUTATION (many sub pairs, e.g. FindBootCsvWithinDirectory: rbp/rbx/r12/r15 all
  reassigned, 9 sub pairs) is NOT crackable by one hand-pin (a single pin was a no-op). It needs the BEAM
  composing MULTIPLE value-pins (one per long-lived value to its image reg), ideally with lane5's
  volatile/barrier ops too. Park such functions for a multi-pin beam run, not hand work.
GOTCHA REINFORCED: NEVER edit these CRLF edk2 files with a Python text-mode read+write -- it flips CRLF->LF
whole-file ([[crlf-edk2-files-edit-safely]]). Use the Edit tool (CRLF-safe). lane3 slipped once on a revert
and recovered via git checkout + Edit.

mut_regpin (varsearch.py, lane3-built, for main): the explicit-register-pin operator. For each decl-block
LOCAL it emits one variant per (local, callee-saved reg): `register T x __asm__("rNN");` + same-line
`__asm__("":"+r"(x));` at x's first def. safe, line-neutral. Skips address-taken locals (can't take & of a
register var) and already-pinned. The BEAM composes several pins to reproduce a whole-function register
assignment (read target regs off rrdiff's sub-map). V1 LIMITATION: pins decl-block locals only, NOT PARAMS
(a param needs a register-copy local + renaming its uses -- v2). Result on FindBootCsvWithinDirectory
(a ~9-pair whole-callee-saved permutation): best = null-check reorder + Info->r14, sim 0.752->0.764,
SIZE-EXACT but NOT byte-exact, PLATEAUED (the param permutation Dir/Buffer/BufferSize is unreachable by v1).
So whole-permutation functions whose callee-saved values are PARAMS need regpin v2 (param pinning) and/or
lane5's volatile/barrier ops composed in. GetBootInfo Status-in-r14 (a local) DID take the pin (0.805).

regpin v2 (mut_regpin_param) FINDINGS: (1) BUG in the first integrated version (f7cb73a): it emitted the
`register T p_r __asm__("rNN") = p;` copy decl but NOT the `__asm__("":"+r"(p_r))` pin -> params had ZERO
effect (all = baseline). Must include the +r pin (same as the local op). (2) Even fixed, the param
register-COPY approach is COUNTERPRODUCTIVE for the common ABI-DIRECT case: the image has the param
directly in a callee-saved reg via the prologue (`mov %rdi,%rbp` = Dir->rbp), with NO copy; our
`T p_r = p; use p_r` ADDS a copy insn the image lacks, so it makes things WORSE (FindBootCsv Dir->rbp copy
= sim 0.706 vs 0.754 baseline, d-ins 65->93). Param-copy only helps if the image genuinely copies the
param. So mut_regpin_param is of LIMITED use; the locals pin (mut_regpin) is the solid, general one.
FindBootCsvWithinDirectory PARKED at best ~0.824 (regpin.Remaining.rbx; Info->r14 0.818): the locals pin,
but the Dir/Buffer/BufferSize callee-saved placement is ABI-direct and not reproducible by source pins.
Added VARSEARCH_PINMAP env seed (operators emit only the mapped reg per var) -- useful to feed a known
rrdiff reg-map so the beam composes the exact assignment instead of greedily locking on a wrong first pick.
varbeam --rules matches op __name__ minus "mut_" (so "regpin_param", NOT "regpinp").

NULL-CHECK OPERAND-ORDER lever (reusable, lane3): a multi-term null guard `(a==NULL)||(b==NULL)||(c==NULL)`
that returns a Status var (with `Status = EFI_INVALID_PARAMETER;` set first) compiles to the image's
COMBINED check (testq/sete/orb .../jne over all terms) vs our SHORT-CIRCUIT (je/je/je) IFF the source
operand order matches the IMAGE'S TEST ORDER. Target order = read it off rrdiff (the testq sequence), NOT
the signature order: CompareCsvTargetToBootLoader's image tests params in signature order
(CsvDir|BootLoader|FileName) -> 0.825->0.856; GetBootInfo's image tests BootInfo (2nd param) FIRST
(BootInfo|Sfs|Found), so signature order was WORSE (0.795 vs 0.805). bitwise `|` does NOT force it
(canonicalizes back); the OPERAND REORDER does. Independent of the frame/callee-saved residual (reordering
the check does not fix "image keeps a value in memory vs ours in callee-saved"). GATE/varbeam caveat
(lane1): NEVER --no-recapture when the tree changed since the last capture -- it compares against a stale
snapshot and reports garbage (CompareCsv slot beam once showed sim 0.50 / dsize -1066 that way).
