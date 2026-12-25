---
name: peicore-cached-ptr-lead
description: PeiCore flipped to REBASED via two fixes (PeiLoadImageLoadImage EntryPoint-read form + a NULL-lib tiny-stub order refinement); how the tiny-function wall was cracked.
metadata:
  type: project
  modified: 2026-12-24T11:54:52.538Z
---

PeiCore is REPRODUCED (REBASED, 2026-12-24). It took two fixes on top of B19, found with
varsearch/fnbound:

1. **G25 rev (a7ca0e3afb)** - PeiLoadImageLoadImage's last non-exact function. The image reads the
   entry point FRESH in the first load-message DEBUG (direct `(VOID *)(UINTN)*EntryPoint` inside the
   macro) and assigns `LoadedEntryPoint` in the statement JUST BEFORE the second DEBUG (early load),
   which that DEBUG uses. Ours had one cached local initialised early and used by both DEBUGs.
   Line-neutral fix in MdeModulePkg/Core/Pei/Image/Image.c: `VOID *LoadedEntryPoint;` (declare only,
   keeps the stack frame so no size cascade), read `*EntryPoint` directly in the first DEBUG, move the
   assignment onto the previously-blank line before the second DEBUG. -> function byte-exact, 276/276.
   (Removing the local entirely instead cascaded 385->30821: it shrank the frame/size.)

2. **B19 rev (16c980ef80)** - the remaining 353 bytes were tiny constructor-less NULL-lib STUB
   placement (all <5 insns, invisible to targetorder). Via fnbound --callgraph + disasm around
   ExtraAction (image 0x823ee3): the image orders OemHookStatusCodeLibNull (two ret-0 stubs),
   PeCoffExtraActionLibNull, BasePerformanceLibNull; our sort gave ExtraAction, BasePerf, OemHook. NOT
   ICF (no --icf flag, sizes match; fnbound's shared @0x820ba4 was ambiguous ret-stub matching). Added
   ("OemHookStatusCodeLibNull","BaseAcpiTimerLib") to the B16/B19 override table so OemHook lands
   before ExtraAction. -> PeiCore REBASED. Gate 90/18/11, 101/119.

LESSON (updates earlier tiny-function-wall pessimism in [[text-order-is-object-level]]): the tiny-
stub placement wall IS crackable when the stubs trace to DISTINCT single-function NULL-lib OBJECTS --
pin them with fnbound --callgraph (callers' call targets give the image addresses), read the object
order from the stub arrangement around a known anchor function, and reorder the LIBRARY INSTANCES in
the override table. Same approach may help TdTcg2Dxe's FilterLibNull stubs.

Still a wall: SecMain.SecMapApicBaseUnencrypted (OvmfPkg/Sec/AmdSev.c) d-ins 24/58, structural/
regalloc, no varsearch mutation helps. varsearch's `cachedptr` rule misfired (undeclared
`EfiFileName`) -- flagged to lane5. See [[sev-cluster-liborder-wall]] (B19/B16 override table).
