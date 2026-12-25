---
name: clang-canonicalizes-control-flow
description: "clang (-Oz, llvmorg-24) canonicalizes control-flow restructuring and commutative-operation source variations to IDENTICAL bytes; don't chase byte-exactness by reshaping guards/returns. Only operation changes or regalloc move bytes."
metadata:
  type: reference
  modified: 2026-12-24T06:00:48.181Z
---

Confirmed repeatedly this session (DxeTpm2MeasureBootLib Tcg2MeasurePeImage/GptTable, PvUefiLib
GetVariable, FallbackEmulationLib BuildCsvTargetPath): the GCE clang (-Oz, no -std -> C23,
llvmorg-24-init) canonicalizes these SOURCE variations to BYTE-IDENTICAL output, so they are
useless as byte-exact levers:
- `(A == NULL && B == NULL)` vs `((UINTN)A | (UINTN)B) == 0` (bitwise-OR pointer guard).
- positive-guard-with-body-inside + single return vs early-return on the negation.
- combined `if (overflow || alloc == NULL) return` + alloc-inside-no-overflow-branch vs two
  separate checks/returns.
- combined two-call error check (call2 only if call1 ok, then `||` return) vs two separate checks.
- `&&`, nested `if`, `||`, and bitwise `&` guards -- clang picks the SAME branch-vs-branchless
  shape regardless of which you write (SimplifyCFG decides on operand speculation cost, not source).
- `__builtin_umul_overflow(a,b)` arg order (commutative mul) -- byte-neutral.

What DOES move bytes: operation-level changes (a genuinely different computation/intrinsic), a
variadic-vs-fixed callee signature (see [[variadic-callee-al-count-lever]]), __LINE__ realigns
(dead-init removal, placeholder balance), and register allocation.

Consequence: Tcg2MeasurePeImage and Tcg2MeasureGptTable are REGALLOC-bound. Their visible structure
already matches the image byte-for-byte; the residual is which callee-saved register holds which
value + spill choices + frame size (PeImage: image keeps protocols in rbx/r15 and spills
ImageAddress/ImageSize to a 0x48 frame; ours uses 0x38). No source lever found across field-store
order, DEBUG arg lists, protocol use counts, guard/overflow/HandleProtocol forms, mul order.
PeImage dead-init realign landed as G98 rev 3 (e89ade9e3e); the function still does not flip.
Branch-vs-branchless differs per function and is opposite to the image at different arities
(BuildCsvTargetPath 2 conds: image short-circuits/ours branchless; ProcessCsv 4 conds: reverse).
See [[byte-exact-levers]], [[non-exact-means-suspect]].
