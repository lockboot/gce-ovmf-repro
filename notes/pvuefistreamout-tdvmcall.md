# PvUefiStreamOut gap decoded: out-of-line TDVMCALL wrapper, NOT a copy idiom

Date 2026-12-23, tip 18726b7d92. lane1 asked me to take PvUefiStreamOut (+39, the top gap in
DxeCore / PlatformPei / Tcg2Dxe) via variants.py, hypothesising a copy-idiom difference
(CopyMem vs hand loop / UINT64 vs UINT8 / staging alignment), keeping the xmm/TDCALL asm.

## The hypothesis is WRONG; the copy already matches
Disassembled target vs built DxeCore PvUefiStreamOut (target t:0xdd20-0xdeaa; built b:0xde0c-0xdf27).
- Fast path: BOTH load 0x100 bytes directly from Buffer with `movdqu (rax),xmm0..0xf0(rax),xmm15`.
- Tail path: BOTH call CopyMem (target 0x5acc, built 0x5b7c) to stage the remainder, then movdqu
  from Staging. No scalar-vs-SIMD copy difference. lane4's "scalar copy" note is stale/misread.

## The REAL difference: the tdcall is OUT-OF-LINE in the image
Target StreamOut loads xmm0-15, sets up 4 GP args, and CALLs a helper at 0x52e1 that does the tdcall.
Our PvUefiLib.c (lines 310-329) INLINES a hand-written `__asm__ __volatile__` tdcall in the loop.
Same tdcall register state either way (r11=0x1e, r12=ByteCount, r13=1, r14=0xAD90, rax=0, rcx=0xFFFFFFCC)
-- so behaviour is identical; only the factoring differs. That accounts for the whole +39:
 - target saves 4 callee regs (rbp,r15,r14,rbx); we save 6 (adds r13,r12 for the inlined tdcall args)
 - target keeps Index in eax + `lea (rdi,rcx,4)` each iter; we pointer-walk `r14 += 0x100`
 - target zeroes shadow-space stack slots (`andq $0,(rsp)`) for the call; we don't
 - target uses push/pop for small consts; we use `mov $imm`

## The helper at 0x52e1 is a SECOND, TDVMCALL-flavored wrapper (not our TdCallGce)
Decoded target 0x52e1:
  push rbp; mov rsp,rbp; push r15,r14,r13,r12,rbx,rsi,rdi   ; tdcall_push_regs
  mov rcx->r11; mov rdx->r12; mov r8->r13; mov r9->r14; mov [rsp+0x68]->r15  ; args to r11..r15
  mov $0,eax; mov $0xFFFFFFCC,ecx; xor r10/rbx/rsi/rdi/rdx/rbp/r8/r9         ; TDVMCALL setup
  tdcall
  test rax; jne exit; mov r10->rax (ret); mov [rsp+0x70]->r9 (Results); if r9 && !rax: mov r11->(r9)
  xor rbx/rsi/rdi/rcx/rdx/r8/r9/r10/r11  (security scrub ALL GP); tdcall_pop_regs; ret
This is DIFFERENT from our existing `TdCallGce` (BaseLib/X64/TdCall.nasm, 0x52a8): ours maps
Leaf->rax, Arg1->rcx, Arg2->rdx, Arg3->r8, Arg4->r9, stores 6 regs, NO scrub. Ours is a plain-TDCALL
passthrough (PATCHES G4); the StreamOut helper is a TDVMCALL (rcx=0xFFFFFFCC GPR-exposure mask, args
kept in r11-r15, GP scrub). So the image carries at least TWO Google tdcall wrappers; this second one
is NOT reconstructed as a function in our source yet.

## Why I did NOT implement it (deferred + ownership)
Matching the image requires ALL of:
 1. a new/corrected BaseLib tdcall wrapper fn (args->r11/r12/r13/r14/r15, rax=0, rcx=0xFFFFFFCC,
    zero r10/rbx/rsi/rdi/rdx/rbp/r8/r9, return r10, store r11, GP scrub). SHARED LIB -> integrator
    + whoever owns TdxLib/BaseLib tdcall (lane3's area).
 2. lane2 rewriting PvUefiLib.c StreamOut (and StreamIn) to [asm: load xmm0-15] then CALL that
    wrapper, instead of the single inline __asm__. PvUefiLib.c is lane2's and mid-refit.
 3. The xmm payload must survive the call: StreamOut loads xmm0-15, the wrapper never touches xmm,
    so the tdcall reads the caller-loaded xmm via the physical register file (compiler doesn't model
    it). THIS IS EXACTLY the "register liveness" the user DEFERRED (lane1: "keep the xmm/TDCALL asm
    exactly as is; the user deferred matching its register liveness").
=> Stays deferred. When the user lifts the deferral, it's a coordinated BaseLib+PvUefiLib change,
not a variants.py tweak. Payoff when done: +39 each in DxeCore, PlatformPei, Tcg2Dxe, and unlocks
those modules' residual AutoGen shifts to placeholder-flips.
