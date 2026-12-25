# TdxDxe byte work (reassigned from lane4)

Starting: DIFF target=30400 built=30336 (-64), gapaudit net +21 / own +11, 144/148-ish.

Two corrections to the task premise:
- NO TdxDxe.c __LINE__ offset. Direct DebugAssert-immediate check: TdxDxe.c assert lines are
  IDENTICAL target vs built (112, 607, 609, 666, 676, 709, 713, 721). Asserts at both 112 (early)
  and 721 (late) match, so no lines were inserted anywhere -> the "~50 offset" was stale. No
  placeholder padding needed.
- The residue was NOT register allocation alone. The top own-code gap AsmRelocateApMailBoxLoopStart
  (+5) is a real MEANING difference: the image's AP mailbox loop uses TDVMCALL mask 0xFFC4 (ours
  0xFFEC) and clears rcx/r10/rsi/rdi/rdx/rbp/r8/r9/r14/r15 before the tdcall (register hygiene);
  ours cleared only r10.

FIX: two upstream edk2 commits we lacked, cherry-picked -x (clean, ApRunLoop.nasm only):
  35f6a2780e OvmfPkg/TdxDxe: Clear the registers before tdcall   -> cbc5b95423
  c1eb477e06 OvmfPkg/TdxDxe: Clear GPR Mask for RBX              -> 3d5e557f0a
After: AsmRelocateApMailBoxLoopStart byte-matches the target (0xFFC4 + full GPR clear). gapaudit
net +21 -> +12, own +11 -> +6. make compare 84/26/5, NO loss.

RESIDUAL (reg-alloc, write-up-and-move-on per lane1-coord): TdxDxeEntryPoint +6 in a 794-insn
function -- 122 target-only vs 116 built-only masked insns, net +6, ABI check clean (no convention
mismatch). That near-equal t/b split is the register-allocation/scheduling signature, not missing
code; no source body rewrite fixes it. Remaining -64 B is this. TdxDxe does not flip to IDENTICAL;
functionally equivalent + now matches the image's AP-loop register hygiene.
