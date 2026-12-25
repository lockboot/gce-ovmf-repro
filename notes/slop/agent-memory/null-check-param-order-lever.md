---
name: null-check-param-order-lever
description: "image's branchless combined NULL check (sete/orb/jne) vs our short-circuit je/je/je = operand ORDER differs; put operands in signature param order"
metadata:
  type: project
  modified: 2026-12-25T01:07:13.606Z
---

lane3 (2026-12-25, CompareCsvTargetToBootLoader 0.825->0.856): when the image tests params with a combined
branchless check (`testq;sete;...;orb;jne`) and ours short-circuits (three testq+je), reorder the
`(A==NULL)||(B==NULL)||(C==NULL)` operands to the IMAGE's test order (read the testq sequence off rrdiff).
CompareCsv's image order = param order; GetBootInfo's is BootInfo-first (param order made it worse).
Fixing the check does NOT by itself fix a separate callee-saved/frame residual (GetBootInfo). `||`->`|` is a
no-op (clang canonicalizes). Seen with `Status = EFI_INVALID_PARAMETER; if (...) return Status;`.

**Why:** lane6 wrongly parked GetBootInfo after trying only `|`; the operand order is the lever.
**How to apply:** check any image entry null-check against param order before calling it a codegen choice.
Related: [[clang-canonicalizes-control-flow]], [[no-regalloc-defeat-framing]].
