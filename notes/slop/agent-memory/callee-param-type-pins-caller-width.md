---
name: callee-param-type-pins-caller-width
description: "A callee parameter's type can pin the CALLER's register width for the argument - a UINTN param the callee immediately truncates to UINT32 forces the caller to zero-extend early and keep the value 64-bit; narrowing the param to UINT32 keeps it 32-bit and changes the caller's whole register allocation"
metadata:
  type: reference
  modified: 2026-12-24T11:59:05.821Z
---

PvUefiPortIOCall went byte-exact in ALL 11 consumers (9f3bb021f6) via a two-line change to the
CALLEE's signature, after being (wrongly) parked as a regalloc wall.

Mechanism: PvUefiStreamOut/PvUefiStreamIn declared `IN UINTN Count` but immediately do
`Total = (UINT32)Count` -- only the low 32 bits are ever used. The image types the param UINT32.
With UINTN, passing a UINT32 `Size` to the UINTN param makes clang zero-extend Size to a 64-bit
reg EARLY (at the call) and keep it there (rbx) for the whole function, so the later loops reused
rbx as bound and needed no extra callee-saved register. Typing the param UINT32 keeps Size 32-bit
in ebx; the loop bounds then zext to a SEPARATE callee-saved reg (r14), the base pointer
re-materialises per loop, and the frame grows by 8 (extra push) -- reproducing the image exactly.

LESSON / LEVER: when the caller's residual is "our value sits in a 64-bit reg (rbx) but the image
keeps it 32-bit (ebx), with a different stack frame / register allocation cascading from it", look
at the CALLEE parameter types of every call the value feeds. A UINTN (or wider) parameter that the
callee truncates to a narrow type forces an early widening in the caller. Narrow the parameter to
how the callee actually uses it (UINT32 here). It is behaviour-identical when the callee already
truncates, and line-neutral (UINTN+spaces -> UINT32+fewer spaces). A split-variable inside the
caller CANNOT reach this -- the width is pinned from outside by the callee's ABI. Related:
[[stack-slot-swap-and-indexed-cache-levers]] (levers combine; recheck after each change),
[[non-exact-means-suspect]] (compiler is the target's own clang -> no "version wall", keep pulling
source levers).
