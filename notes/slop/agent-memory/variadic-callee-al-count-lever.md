---
name: variadic-callee-al-count-lever
description: "An image `xorl %eax,%eax` right before a SysV call = the %al vector-arg count, meaning the CALLEE is declared variadic; declare it `(fixed, ...)` to reproduce. Made Tcg2Pei MeasureNonHostInfo byte-exact (G35 rev, bc49acb7dc)."
metadata:
  type: reference
  modified: 2026-12-24T05:04:12.108Z
---

In the GCE clang snapshot (llvmorg-24-init) there is no `-std`, so it defaults to C23 where an
empty `()` parameter list means `(void)` and K&R/unprototyped calls do NOT exist. Therefore the
ONLY construct that emits `xorl %eax,%eax` (the SysV %al = number-of-vector-registers count)
immediately before a call is a call to a VARIADIC function.

Lever: if the image shows `xorl %eax,%eax` (or `movb $N,%al`) right before a `callq` that ours
lacks, the image's CALLEE is declared variadic. Declare and define it `Ret Name (fixed args, ...)`.
A variadic callee that never calls va_start needs NO register-save prologue, so its own body/bytes
are unchanged (verify the image's callee prologue is minimal, e.g. just `subq $imm,%rsp`, before
applying). This fixes the CALLER byte-exact.

Worked: Tcg2Pei BuildNonHostInfo declared `(OUT GCE_NONHOST_INFO *Info, ...)` -> MeasureNonHostInfo
byte-exact (d-ins 0), BuildNonHostInfo own bytes unchanged (prologue subq $0x28). G35 rev
bc49acb7dc -> merged 69c30e2b26.

Related: [[zero-line-decl-lever]] (the older forward-decl/return-check angle; the unprototyped `()`
form is now impossible under C23). [[oz-inlining-linkage-lever]].

Tooling: tools/builderr.sh <build log> surfaces the real clang diagnostic (build.py otherwise
suppresses clang stderr, showing only "error 7000"). Run from a tree with edk2/, toolchains/, SNAP.
