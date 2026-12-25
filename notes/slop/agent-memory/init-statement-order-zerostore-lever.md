---
name: init-statement-order-zerostore-lever
description: "source init-statement order controls clang's entry zero-store emission order for escaped locals"
metadata:
  type: project
  modified: 2026-12-25T13:26:54.627Z
---

For escaped locals that need cleanup-path null-init (address taken via &x in a call, and read in a
Done/cleanup block on early-goto paths), clang emits the entry null-init stores in the order of the
EXPLICIT init statements in source (e.g. `x = NULL;` lines), NOT alloca/decl order and NOT first-use
order. Reorder those assignment statements to match the image's zero-store order.

Confirmed on BdsDxe/CompareCsvTargetToBootLoader (G-stack, Dec 2026, comparecsv-byteexact.patch):
irlab emit showed the block-%20 null-stores follow source lines 785-794 exactly; reordering them in
IR and `irlab cc` propagated to the backend output (handle confirmed, not backend scheduling). Moving
`LoaderInfo = NULL; LoaderInfoSize = 0;` to LAST (after `IsDir = TRUE;`) matched the image.

Separate from the SLOT-OFFSET lever: stack-slot offsets come from X86FrameLowering::orderFrameObjects
density (use-count x size); when densities TIE, stable_sort keeps DECL (alloca) order, END=smallest
offset -- so the local that needs the smallest offset must be DECLARED last. Both levers were needed
for CompareCsv (decl reorder for slots + init-statement reorder for store order), plus a register pin
for the one genuine rsi/rdi choice. See [[knife-edge-means-compensating-error]] and
[[findbootcsv-pressure-divergence]].

The IR-check method (lane1): irlab emit -> find the stores -> reorder in IR -> irlab cc; if the backend
output changes to the target order, the IR order (hence a source statement) is the handle; if not, the
backend schedules it and that's a HOLD reason. See [[tooling-precision-and-ir-instrument]].
