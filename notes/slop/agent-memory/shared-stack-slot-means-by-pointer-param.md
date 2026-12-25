---
name: shared-stack-slot-means-by-pointer-param
description: "in the image a stack slot SHARED between a caller's buffer and an inlined callee's buffer => the callee takes the caller's buffer by POINTER (param), separate locals only for non-shared uses; frame-size match confirms the structure"
metadata:
  type: project
  modified: 2026-12-24T15:15:15.510Z
---

G154 TdxDxeEntryPoint (TdxDxe.c). The image shared ONE stack slot (0x48)
between the entry point's own TD_RETURN_DATA (TDINFO) AND the VM_RD/VM_WR
buffers inside the inlined TdxDxeEnableTdFeatures, with a SEPARATE slot (0x78)
only for the once-used SYS_RD read (and 0x88 a spilled Features0). Ours gave the
inlined callee its OWN TD_RETURN_DATA => a 4th buffer, frame 0x80 vs image 0xa8.

LEVER: a slot shared in the image between a caller buffer and an inlined callee's
buffer means Google's callee takes the caller's buffer BY POINTER (a parameter),
and keeps separate locals only for the uses the image does NOT share. Fix:
change `TdxDxeEnableTdFeatures (VOID)` -> `(TD_RETURN_DATA *ReturnData)`, use
`*ReturnData` for the shared (VM) calls, a local `SysReturnData` for SYS_RD;
caller passes `&TdReturnData`. Line-neutral (token-only edits). Safe when the
callee's writes to the shared buffer complete before the caller's own use (here
VM calls at line 634 finish before TDINFO overwrites TdReturnData at 665).

RESULT: frame collapsed 0x80 -> 0xa8 and MATCHED the target exactly; the 3
buffers landed on 0x78/0x48/0x88 as the image; d-ins 49 -> 43, differing bytes
-367. FRAME-SIZE MATCH is the confirmation the buffer architecture is right (cf.
[[shrink-wrap-can-be-source-driven]] -- frame changes are source-driven signals).
Residual 43 was regalloc (r14<->r15) + a TdCallGce arg-placement diff (lane2's
G81 wiring) -- landed as a partial (same policy as ApplyPcd G152).

G155 (follow-up): decoded the VM_WR TdCallGce arg placement register-by-register
and CORRECTED G81. TdCallGce(Leaf,Arg1,Arg2,Arg3,Arg4,Results) ->
TDCALL RAX=Leaf, RCX=Arg1, RDX=Arg2, R8=Arg3, R9=Arg4, out=Results (from
TdCall.nasm G4 shuffle: the nasm/BaseLib.h mapping is CORRECT; only the C
call-site arg ORDER was wrong). Image VM_WR = TdCallGce(VM_WR, 0,
TD_FIELD_TDCS_CTL, bit, bit, NULL) => field->RDX, data->R8, mask->R9, out=NULL
(standard TDG.*.WR). Ours/G81 was TdCallGce(VM_WR, field, bit, bit, 0, ReturnData)
=> field in RCX, mask R9=0 (a no-op masked write -- would NOT enable the feature
the image enables). G81's row claims it moved the mask OUT of R9 to 0 believing
that matched the image; it's the reverse. VM_RD calls already matched. d-ins 43
-> 35; residual now pure regalloc (r14/r15 swap, VM_RD block scheduling, X2APIC
rematerialization). Mechanics (values only, no vuln claim) in
notes/security/tdx-vm-wr-feature-enable.md. Lesson: decode TDCALL call sites by
mapping EACH C arg through the wrapper's reg-shuffle to the final TDCALL input
register; a wrong call-site arg order looks like regalloc in the ndiff but is a
real value/placement diff.
