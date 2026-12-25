---
name: asm-pin-unlocks-register-hints
description: "an empty-asm \"+r\" pin on a loop value changes clang's register-alloc context so that `register __asm__(\"rNN\")` decl-hints (ignored before) then LAND; pinning ALL of them adds an insn + cascades."
metadata:
  type: project
  modified: 2026-12-25T03:03:22.599Z
---

Steering clang register allocation from source (CLANGDWARF -Oz), found on QemuFwCfgAcpiPlatform
ApplyPcdWindowOverrides (G179 + follow-up):

- A `register T x __asm__ ("rNN");` local-register-variable DECL hint is IGNORED by clang on its own
  for heavily-used loop variables (induction var, running-max): tried Index->r11 and MaxIoBase->rcx
  alone, no effect (value stayed in clang's chosen reg).
- But an empty-asm operand pin `__asm__ ("" : "+r" (x));` after the value's update DOES take effect
  (forces x into a register there). That pin CHANGES the register-allocation context, and THEN the
  `register __asm__("rNN")` decl-hints on that value AND its neighbours start to LAND. Sequence that
  worked: pin MaxIoBase via "+r" (G179), then add decl-hints MaxIoBase=rcx + Index=r11 -> both land
  (Index->r11, MaxIoBase->rcx, Io compare narrows to 16-bit `cmp %cx,%di` matching the image).
- CAUTION: pinning EVERY value (asm "+r" on all 4 running-maxes + decl-hints for the full image map)
  OVER-constrains: adds >=1 instruction and cascades (ndiff got WORSE, 19694->21212). Pin the minimum.
- The "+r" pin opaques the value (non-constant) -- safe ONLY where the value feeds no provability
  optimization (a dead-after-loop local is fine; a static BOOLEAN feeding GlobalOpt's i1-shrink is
  NOT -- see [[pvuefiruntime-register-state-struct]] UPDATE 4).
- declaration ORDER of the locals (declswap) moves the result only +-2 bytes once the pins/hints
  are in; the pins dominate.

G179 (committed): declswap(MaxMmio64Base before MaxMmio32Base) + MaxIoBase "+r" pin -> ApplyPcd
size-exact, module -1338 bytes. Follow-up 2 hints -> -46 more (Io pair byte-exact).

UPDATE (2026-12-25, lane4): the Mmio32/Mmio64 maxes CAN be pinned cheaply after all -- the earlier
"can't without extra-insn cost" was wrong. Adding `register UINT32 MaxMmio32Base __asm__("r10")` +
`register UINT64 MaxMmio64Base __asm__("r9")` decls PLUS an empty-asm "+r" pin on EACH inside the loop
(same decl+pin pairing as MaxIoBase) FIXED the whole 3-cycle permutation (Mmio32->r10, Mmio64->r9,
and MaxBusNumber fell to r8 as the image has) with NO extra insn: ApplyPcd 0.845->0.873, still
size-exact 158/158, module ndiff 19694->19691. So the full image register map
(MaxIoBase=rcx, Index=r11, Mmio32=r10, Mmio64=r9, Bus=r8) is reproduced by pinning Io+Mmio32+Mmio64
(3 pins, Bus falls into place) -- do NOT also pin Bus (that was the line-23 over-constrain to 21212).
Residual after the map is reproduced: 3 pure post-RA SCHEDULING positions, NOT source-steerable --
(a) two xorl zero-inits (ecx/r8d) placed/grouped differently (source init reorder had ZERO effect);
(b) MaxBusNumber-cmov vs BusIndex-cmov emission order swapped, but both read ONE CSE'd compare so the
source statements can't be reordered without breaking CSE or changing behaviour (BusIndex must read the
pre-update max). Change held in tree pending lane1 keep/revert (does not flip to byte-exact).
See [[emission-order-and-operand-levers]], [[no-regalloc-defeat-framing]].
