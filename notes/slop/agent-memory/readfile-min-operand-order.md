---
name: readfile-min-operand-order
description: "BdsDxe ReadFileToNewBuffer -0x4 -> -0x3 via MIN OPERAND ORDER (image keeps the FIRST MIN operand's register as the result base); F2 (+3) is a return-join-register coalescing artifact (verified not behaviour)"
metadata:
  type: project
  modified: 2026-12-25T16:15:41.006Z
---

BdsDxe/ReadFileToNewBuffer (GooglePkg/Library/FallbackEmulationLib/FallbackEmulationLib.c:267-350),
long parked at own-size -0x4. Decomposed into F1 (+1) + F2 (+3) by prior lanes.

**F1 CLOSED (lane6, 2026-12-25) -- MIN OPERAND ORDER is the structural fix.** `ReadSize = MIN(MaxSize,
(UINTN)Info->FileSize)`: the image lowers MIN keeping the FIRST operand (MaxSize) in its register as
the cmov result base (`cmpq %r15,%rax; cmovbq %rax,%r15` -> ReadSize stays in MaxSize's callee-saved
r15 -> `movl %r15d` has a REX byte). Ours loaded FileSize into rdi and kept the SECOND operand as the
base (`cmovbq %r13,%rdi` -> ReadSize caller-saved rdi -> `movl %edi` no REX = the -1). FIX (behaviour-
identical, line-neutral): swap the MIN operands -> `ReadSize = MIN((UINTN)Info->FileSize, MaxSize);`.
Result: own-size -0x4 -> -0x3, divergent 57 -> 34, and it fixed the ENTIRE arg permutation -- ours
prologue is now byte-identical to the image (MaxSize=r15, Buffer=r12, File=r13). Held at
work/lane6/readfile-min-swap.patch (not committed; -0x3 is non-exact so per all-or-nothing it does not
flip alone). LESSON: MIN/MAX result-register follows OPERAND ORDER; when a MIN result colours to the
wrong (caller-saved) register, try swapping the macro operands.

**F2 (+3) OPEN -- return-join register coalescing, verified NOT a behaviour diff.** The image's
merged return routes the final value rsi->rbx->rax (joins on rbx; the NULL-check return enters
rbx-direct at 0x16143, the GetFileInfo-error paths enter at 0x16140 with InfoStatus in rsi->rbx);
ours is tighter rsi->rax (joins on rsi). Applying [[register-tie-verify-def-chain]]: the image's rsi
holds InfoStatus and rbx holds Status at the merge, but the GetFileInfo region is byte-identical both
sides (`cmovsq %rsi,%rbx` sets Status=InfoStatus the same) and every path returns the correct value --
so it is a coalescing artifact, NOT a TdxDxe-style buffer/behaviour diff. Levers that no-op: literal
`return EFI_INVALID_PARAMETER` at the NULL check (clang folds ==Status), nested-if Data-first (prior).
The image is LARGER by a redundant copy ours elides; can't faithfully ADD one.

GHIDRADIFF VERDICT (lane6, 2026-12-25, tools/ghidradiff.sh, OpenJDK 25, on G260 14d659457a + MIN swap):
with the MIN swap the ONLY remaining pseudo-C hunk is the cleanup-guard `&&` order, and F2's +3 copy is
INVISIBLE in decompilation (both sides = `return N10`) -> F2 is REGISTER-ONLY (image return-join
rsi->rbx->rax, ours rsi->rax). The `&&` hunk: IMAGE is Data-first `(Data!=0)&&(Status<0)` = OUR ORIGINAL
source order; OURS decompiles to Status-first REGARDLESS of C operand order (built both `Data&&Status`
and `Status&&Status`: fncmp identical -0x3/34, ghidradiff ours=Status-first both) -> clang canonicalises
the && by the Done-region register state, NOT source; HUNK 2 is 0-byte and unsteerable. (lane5's
transcription had the sides flipped.) So BOTH F2 (+3) and F3 (&&) are symptoms of the Done-region
return-join reg differing (image rbx, ours rsi); the MIN swap matched the PROLOGUE permutation but not
that join. STATUS (lane1): HOLD at -0x3, MIN swap kept as held patch (work/lane6/readfile-min-swap.patch,
base 14d659457a) -- a faithful source match that lands with the flip. ReadFile is a PERMUTER target for
lane2's upcoming tool (pin-free, reform-fixable) starting from the MIN-swap base. Same greedy-join class
as IsCert F2 / Pkcs7. OPEN at -0x3.
