---
name: applypcd-declorder-residual
description: ApplyPcdWindowOverrides BYTE-EXACT (G259) via decl-first + bus-ternary-swap; two faithful source lines, varbeam-found
metadata:
  type: project
  modified: 2026-12-25T15:16:21.423Z
---

QemuFwCfgAcpiPlatform/ApplyPcdWindowOverrides: BYTE-EXACT, committed G259 (6d5477de69). Was size-exact
+0x0 / 9 divergent. The built already used the IMAGE's exact register assignment; the only diffs were
instruction SCHEDULING (pre-loop accumulator inits + the final bus cmov pair). varbeam (upgraded) +
manual finish solved both. work/lane3/applypcd-byteexact.patch.

FIX (confirmed build + fncmp EXACT + cfgdiff clean; faithful, line-neutral, pin-free):
1. Declare `UINT8 MaxBusNumber;` FIRST (right after `UINTN Index;`). Declaration order is the clean
   lever for the entry-init scheduling -- fixed 7 of 9 incl. the `xorl %ecx` vs `pushq $-1; popq %r15`
   tie. varbeam threaded it -9 -> -5 -> -2 by composing declswaps that move MaxBusNumber to the front.
   A manual IR loop-header PHI reorder is NOT the lever (it perturbs regalloc: rename-only is RAW=EXACT
   but reordering the phis reassigns ecx<->r8/r10<->r11). See [[init-statement-order-zerostore-lever]].
2. Swap the two bus ternary STATEMENTS so the running max updates BEFORE the index:
     MaxBusNumber = (BusNumber >= MaxBusNumber) ? BusNumber : MaxBusNumber;
     BusIndex     = (BusNumber >= MaxBusNumber) ? (INT32)Index : BusIndex;
   Fixes the last 2 (the cmov pair). FAITHFUL: both ternaries test the SAME condition on the PRIOR
   MaxBusNumber (compiler emits one compare + two cmovs on the same flags, independent dest regs), so
   the result is identical in every case (when true, BusIndex's recomputed `BusNumber >= BusNumber` is
   still true; `>=` keeps the equal case consistent). Byte-exact with the image = the image's own order.

LESSON: scheduler ties among independent instructions (entry inits, the cmov pair) that "look
unreachable" ARE reachable via SOURCE statement/declaration order -- NOT via IR phi reorder. The
upgraded varbeam (main, fncmp-window positional scorer + mut_ivorder/mut_ifpolarity) composes
declorder/stmtswap chains the hand sweeps missed; lane2's mut_ivorder flipped ParseCsv's Dump loop
(Index++,Ptr++ -> Ptr++,Index++, 3->2 div). Do not call such residuals walls. See
[[findbootcsv-pressure-divergence]], [[no-regalloc-defeat-framing]].
