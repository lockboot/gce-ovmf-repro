---
name: secmapapic-ir-diffs
description: "SecMapApicBaseUnencrypted (SecMain) RESOLVED byte-exact (G190): pointer-increment loop + (AddressMask & ~EFI_PAGE_MASK) paren-grouping + if operand-swap; prior 'refuted/parked' superseded"
metadata:
  type: project
  modified: 2026-12-24T20:19:22.090Z
---

RESOLVED (lane6, G190, commit 070716d71f): SecMapApicBaseUnencrypted (AmdSev.c, SecMain, PvUefi-free)
is BYTE-EXACT (variants.py d-ins 0, sim 1.000). SecMain now 249/249 functions exact; non-exact total
21->20. Three semantics-preserving source levers together, read off the image codegen (target
0xfffdbaad-0xfffdbb93):

1. LOOP: walk a running pointer -- `for (Index = 0, Entry = PageTable; ...; Index++, Entry++, ...)`
   and drop the inner `Entry = &PageTable[Index];`. The image keeps the entry address in one register
   (lea 0x810000(,%rdx,8),%r8) dominating all 4 stores; the index form let clang recompute the base.
2. SETUP mask-association: group `(AddressMask & ~(UINT64)EFI_PAGE_MASK)` with PARENTHESES in the
   Pml4/Pdpt/Pd expressions (NOT a named temporary). Reproduces the image's Cr3 & (AddressMask &
   ~PAGE_MASK) with the combined mask formed once, WITHOUT the frame growth / callee-saved %rbx a
   named temp caused.
3. IF operand-swap: `if ((~SevEsWorkArea->EncryptionMask & (PhysicalAddress ^ ...)) == 0)` -- mask on
   the LEFT of the commutative &, so the mask read is emitted before the xor, as in the image.

KEY LESSON (overrides this note's earlier "refuted"/"parked"/"wall" conclusions, which were WRONG):
- the combined-mask association is steerable WITHOUT the callee-saved-reg penalty: use paren grouping
  in the expression, not a `UINT64 CombinedMask = ...;` temporary (the temp was what forced %rbx).
- the loop lea-fold IS steerable: the pointer-increment induction form defeats the base-fold; no
  value-use / ASSERT trick was needed (the earlier CGP-value-use hypothesis was a red herring).
- method that worked: variants.py with the CORRECT --target-range (the auto-estimated range overshot
  into the next function and inflated d-ins; bound to the real retq). Test levers singly, then stack
  the ones that lower d-ins. See [[convscan-tool]], [[no-regalloc-defeat-framing]].

SecMain the MODULE still DIFF: SEV-cluster library/link-order layout only (400 bytes, same size,
248/249 in place) -- separate from this function. Contrast [[platformpei-minus64-regalloc]] (still a
symmetric register+stack permutation; not yet cracked).
