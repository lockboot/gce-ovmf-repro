---
name: reg-permutation-is-field-choice
description: a whole-function callee-saved register permutation can be ONE field-access choice; reverse-rename to isolate the real operand diff
metadata:
  type: project
  modified: 2026-12-24T19:43:49.769Z
---

G170 (DxeCore CoreLoadPeImage, was 0.672, DxeCore's sole non-exact). The entire
visible diff was a 4-way permutation of the callee-saved set {rbx,r12,r14,r15}
holding the long-lived values (Image, &Image->ImageContext, EntryPoint,
DstBuffer). It was NOT a regalloc wall: the cause was a single source operand.

Method that cracked it:
1. Anchor the function on a unique prologue insn (`subq $0x128,%rsp; movl %r9d,%ebp`)
   to get a true-aligned diff; difflib's best-window latched 83 insns early onto a
   prior function's identical prologue and understated the ratio.
2. Build the value->register map from the prologue arg-saves, then REVERSE-RENAME
   the built body (regex swap r14<->rbx, r15<->r12 per the mapping) and re-diff.
   337/347 matched -> the permutation is a symptom; find the few real residuals.
3. The one true residual: target `movq 0x108(%Image),%rdx` vs ours
   `movq (%&Ctx),%rdx` — reading ImageContext.EntryPoint (ImageContext+0x18 =
   Image+0x108) vs ImageContext.ImageAddress (+0x00). Source line 878:
   `PvUefiLogModuleLoadEvent(EfiFileName, Image->ImageContext.ImageAddress)` ->
   image passes `...EntryPoint`. Changing it made DxeCore byte-identical.

Why it flips the permutation: reading EntryPoint at Image+0x108 goes through the
Image BASE register, adding a use -> raises Image's live-range weight -> Image wins
the first callee-saved slot (rbx) as in the image. A field-access choice changes
spill weights, which reorders the greedy allocator's assignment. Line-neutral.

Lesson: when a function differs only by a callee-saved permutation, don't park it
as regalloc. Reverse-rename to expose the handful of real operand diffs; a single
differing field/operand is usually both the behaviour reconstruction AND the lever
that re-seats every register. [[no-regalloc-defeat-framing]] [[no-wall-language-reframe-residuals]]
Tool: scratchpad fndiff scripts (anchor+rename+unified_diff) over the fnmatch .tgt.s/.built.s.
