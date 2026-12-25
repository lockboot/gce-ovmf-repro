---
name: argcheck-order-and-eqsuccess-levers
description: "two source levers for GCE edk2 wrapper functions - arg-check term ORDER controls clang branchless-vs-short-circuit, and ==EFI_SUCCESS vs !EFI_ERROR"
metadata:
  type: project
  modified: 2026-12-24T05:56:23.162Z
---

Two net-zero source levers that made BaseCryptLibPvUefi host-doorbell wrappers byte-exact (G104
X509GetTBSCert; applies to the whole family: Pkcs7GetSigners, PvUefiPkcs7GetSigners, AuthenticodeVerify,
X509GetTBSCert - each is "arg-check then delegate to a PvUefi* doorbell"):

1. **Arg-check term ORDER decides branchless vs short-circuit.** For a multi-term `||` guard mixing
   pointer null-checks and a range check (`Size > INT_MAX`), clang -Oz emits DIFFERENT code by order:
   - range-check FIRST (`(Size > INT_MAX) || (p==NULL) || ...`) => BRANCHLESS (setcc + or-chain + one jne);
   - range-check LAST (`(p==NULL) || ... || (Size > INT_MAX)`) => SHORT-CIRCUIT (cmp;ja / test;je per term),
     which is what the GCE image has.
   It is the ORDER, not the spelling: rewriting the `||` chain as separate `if(...)return FALSE;`
   statements does NOT change it (tested, identical codegen). Same compiler, so a branchless-vs-short-circuit
   mismatch = the image's source orders the terms differently (confirms lane1-coord: same compiler + same
   IR => same branch choice, so the IR/source differs - here, operand order). Diagnose: target shows N
   separate `je/ja` to a common return; ours shows setcc/sete + orb chain + one branch.

2. **`== EFI_SUCCESS` vs `!EFI_ERROR`.** `return (BOOLEAN)!EFI_ERROR(doorbell(...))` compiles to
   `test rax; setns al` (sign bit = Status>=0). The image uses `test rax; sete al` (Status==0), i.e. the
   source is `(doorbell(...) == EFI_SUCCESS)`. Behaviour differs on warning statuses; the image's behaviour
   is ==SUCCESS, so match it. The `sete`-vs-`setns` on the return value is the tell.

Verify with variants.py (d-ins 0 = byte-exact). Shared lib (BaseCryptLibPvUefi, sole consumer
SecurityStubDxe): exact-set check before/after. NOTE a byte-exact gain that SHRINKS a function raises
raw ndiff of the other non-exact functions after it (rip-disp layout ripple) - that is cosmetic, the
exact-set is the real metric. See [[oz-inlining-linkage-lever]] (the other wrapper lever, G103) and
[[byte-exact-levers]].
