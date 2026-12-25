---
name: stack-slot-swap-and-indexed-cache-levers
description: "BmEnumerateBootOptions byte-exact recipe - indexed-value caching, De Morgan guard inversion, dropping a dead init, and decl-order stack-slot steering (recheck decl order AFTER each structural change); compiler is the target's own clang so there is no \"version wall\""
metadata:
  type: reference
  modified: 2026-12-24T11:37:32.133Z
---

BmEnumerateBootOptions (UefiBootManagerLib / MdeModulePkg/.../BmBoot.c) went byte-exact in BOTH
BdsDxe and UiApp (G24 rev 11, a660f0234c). Four source levers, each verified with variants.py
(d-ins 36 -> 0); all pure codegen-matching, same behaviour:

1. **Cache an indexed value across a call.** Image loads `Arr[i]` once into a CALLEE-SAVED reg
   and reuses it across two calls; ours reloaded into a caller-saved reg each time. Fix: a local
   `T x = Arr[i];` used at both call sites (here the two OpenProtocol calls). 36 -> 25.
2. **De Morgan guard inversion.** Image lowered `if (!EFI_ERROR(s) && p != NULL) { body }` as the
   INVERTED form (sets/sete/orb): write it `if (EFI_ERROR(s) || (p == NULL)) {} else { body }`.
   Operand-swap and `== EFI_SUCCESS` do NOT reproduce it; the explicit inverted/else does. 25 -> 22.
3. **Drop a dead initialiser.** `p = NULL;` before `OpenProtocol(..., &p, ...)` is dead when the
   only read is guarded by `&&` short-circuit on an earlier error check; the image omits the store.
   Removing it got insn count exact. -> 20.
4. **Stack-slot steering by declaration order.** Two address-taken locals (HandleCount,
   LoadFileDevicePath) took SWAPPED stack slots vs the image. Declaring LoadFileDevicePath before
   HandleCount fixed it. 20 -> 6 (rest were __LINE__). CRITICAL: decl order had NO effect when
   tested BEFORE lever 3 -- dropping the dead init changed the live ranges so that decl order then
   determined the slots. So re-test decl order AFTER each structural change, not once.

Residual __LINE__ (7 ASSERTs) closed with net-zero `#line` directives (image numbers + a restore
line), file line count unchanged so downstream exact functions don't move. See
[[line-directive-realignment]].

OVERARCHING LESSON (lane1-coord): the build uses Google's OWN clang, so a "clang-version /
regalloc wall" is NOT an available explanation -- every byte difference is reconstructable from
source. Do not park a function as a codegen wall; keep pulling source levers. (An earlier draft of
this note wrongly called the slot-swap + polarity a wall; that was refuted.) Related:
[[clang-canonicalizes-control-flow]], [[non-exact-means-suspect]].
