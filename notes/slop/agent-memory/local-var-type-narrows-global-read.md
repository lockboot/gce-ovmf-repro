---
name: local-var-type-narrows-global-read
description: "a UINT32 local (not the shared PCD) makes clang read only the low dword of a UINT64 const/global (movl vs movq) and can cascade a whole block into alignment; narrow the LOCAL, not the shared PCD"
metadata:
  type: project
  modified: 2026-12-24T14:54:55.254Z
---

G153 PvUefiRuntimeDxeInitialize byte-exact. The image read the FixedAtBuild
`PcdOvmfPvUefiSharedMemBase` (a UINT64 const global) as 32-bit (`movl` of the
const's low dword) and held the value in a 32-bit reg => its `SharedBase` local
is UINT32, not EFI_PHYSICAL_ADDRESS. Declaring `UINT32 SharedBase` +
`(UINT32)PcdGet64(...)` makes clang emit the `movl` (reads only the low 4 bytes
when it proves the high bytes unused).

CASCADE: fixing this one read realigned the ENTIRE downstream block
(SharedBase/AddMemorySpace/SetMemorySpaceAttributes). The apparent extra
difference -- image `je;jns` (nested) vs our flattened `setne/sets/andb/cmpb/jne`
branch -- was an ALIGNMENT ARTIFACT of the 64-bit read, NOT a separate codegen
diff. d-ins 21->10 from the type change alone, then 10->0 after #line realign.
Lesson: before chasing a branch-shape delta as its own lever, fix any width/read
mismatch upstream of it; the diff aligner mis-attributes shifts.

DON'T narrow the shared PCD globally: making the .dec UINT64->UINT32 REGRESSES
+11 (breaks PvUefiLib.c:502 mRequestSharedPA's 64-bit read of the SAME PCD across
~11 consumers; FixedPcdGet sites are byte-neutral since the value is an
immediate). The PCD is genuinely UINT64; only the one consumer's LOCAL is
narrowed. Related: [[callee-param-type-pins-caller-width]] (that's a param type
pinning a caller; this is a local type narrowing a global read).

Residual __LINE__: this function is LAST in PvUefiRuntimeDxe.c, so number-only
`#line <img>` before each of the 10 asserts is free (nothing below shifts); see
[[line-directive-realignment]]. fnbound.py MAIN mode (NOT --callgraph) gave the
correct range 0x58c0-0x5e28; funcmatch/fnbyname mis-bounded it to a sibling.
