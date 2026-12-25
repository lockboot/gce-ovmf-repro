---
name: gonevirtual-dce-lever
description: "PvUefiGoneVirtual RESOLVED (G149): same-TU =0 DCEs the doorbell branches, but constant-0 in a SEPARATE opaque TU keeps them AND matches the image's 3-byte xor;ret; global-read was +4 bytes (funcmatch masked it), -154k bytes cross-module"
metadata:
  type: project
  modified: 2026-12-24T22:46:55.831Z
---

GCE edk2 reproduction, "4c" PVUEFI_GONE_VIRTUAL issue, resolved 2026-12-23 on tip c0e777ab2c.

`PvUefiGoneVirtual()` is `return (BOOLEAN)(PVUEFI_GONE_VIRTUAL);` where PVUEFI_GONE_VIRTUAL is a
per-instance CC_FLAGS define. The base instance (PvUefiLib.inf) had `-DPVUEFI_GONE_VIRTUAL=0`, so
clang IPSCCP folded the function to constant FALSE and dead-code-eliminated every
`if (... && PvUefiGoneVirtual())` doorbell branch -> plain consumers lost ~7 calls each (PvUefiCall
25 image / 18 built).

**Fix:** base instance reads the module global instead -- `-DPVUEFI_GONE_VIRTUAL=mPvUefiGoneVirtual`
(an already-declared, never-written external BOOLEAN at PvUefiLib.c:122). External + unwritten =>
runtime-FALSE but NOT a compile-time constant, so the branches survive DCE exactly as in the image.
One inf line; no __LINE__ shift (the macro keeps the body one physical line).

Result: +7 total functions recovered in each of 9 base-instance consumers (PvUefiPei, PlatformDxe,
PlatformPei, DxeCore, BdsDxe, Tcg2Dxe, Tcg2Pei, UiApp, AmdSevDxe), +6..+9 newly byte-exact; DxeCore
reached exact target size. Caveat: raw differing-bytes (ndiff) RISES when you re-add previously-DCE'd
code -- it shifts all downstream displacements. Judge such a change by function-exact count
(make fnmatch / metrics "functions not exact"), NOT by ndiff, which is displacement-sensitive.

CURRENT STATE (updated 2026-12-24): ALL THREE instances now read a GLOBAL (none use =0):
- base (PvUefiLib.inf) + crypt (PvUefiCryptLib.inf): -DPVUEFI_GONE_VIRTUAL=mPvUefiGoneVirtual (the 4c fix
  above; branches survive DCE; PvUefiGoneVirtual byte-exact in every boot-time/crypt consumer). So the old
  "boot-time is a constant 0" lead is WRONG -- boot-time reads the global and is exact.
- runtime (PvUefiRuntimeLib.inf): was -D"PVUEFI_GONE_VIRTUAL=EfiGoneVirtual()" (an out-of-line call to
  UefiRuntimeLib, 4 insns) -> the image instead reads the module's own SVAM flag directly: PvUefiGoneVirtual
  @image 0x43ee = `movb mGoneVirtual(%rip),%al; ret`. FIXED to -DPVUEFI_GONE_VIRTUAL=mGoneVirtual (G109's
  external BOOLEAN set TRUE at PvUefiRuntimeDxe.c SVAM handler), with a line-neutral `extern BOOLEAN
  mGoneVirtual;` on a repurposed blank line in PvUefiLib.c (file-scope, unreferenced + harmless in base/crypt),
  keeping UefiRuntimeLib in [LibraryClasses] for its AutoGen count. PvUefiGoneVirtual now byte-exact in ALL 11
  consumers incl PvUefiRuntimeDxe; behaviour-equivalent (mGoneVirtual and EfiGoneVirtual's mEfiGoneVirtual are
  both TRUE post-SVAM). mGoneVirtual is plain BOOLEAN (NOT volatile) -- match qualifiers in the extern.
RESOLVED (2026-12-24, G149 2d11006d51): the global-read form was WRONG -- the image's
base/crypt/runtime PvUefiGoneVirtual is the 3-byte constant-FALSE `xor %eax,%eax; ret`, while our
global-read body (`movzbl mPvUefiGoneVirtual(%rip),%eax`) is 7 bytes = +4. funcmatch MASKED this
(rip-disp masking scored it "exact") but the 4-byte body shifted EVERY downstream function + rodata
+ .data object by 4 in all ~9 non-crypt consumers -- the dominant cross-module size residual. Fixing
it (constant-FALSE) was -154,006 differing bytes; AmdSevDxe 10637->631, PlatformDxe 13526->547,
PvUefiPei 3632->220, UiApp ->477, DxeCore 131604->103943.

CORRECTION for the RUNTIME instance (B71, lane4, 43e4875bad): G149's constant-FALSE was WRONG for the
RUNTIME instance. The image's PvUefiRuntimeLib doorbell/confidential paths call UefiRuntimeLib's
EfiGoneVirtual() (7B `mov mEfiGoneVirtual(%rip),%al; ret` @image 0x43ee, reading RuntimeLib's .bss flag
set by RuntimeLib's own SVAM handler) -- 14 call sites, matched 1:1 to our 14 PvUefiGoneVirtual() calls.
Fix = B94 per-instance -D redirect, INF-only (no PvUefiLib.c edit): PvUefiRuntimeLib.inf adds
-DPvUefiGoneVirtual=EfiGoneVirtual AND -DPVUEFI_GV_ABI=EFIAPI (PvUefiLib.c #includes UefiRuntimeLib.h, so
the macro'd prototype must match EfiGoneVirtual's EFIAPI decl) and EXCLUDES PvUefiGoneVirtual.c from
[Sources]. Base+crypt keep the constant-FALSE stub (UiApp stays byte-identical -> per-instance split).
PvUefiRuntimeDxe bytes 12467->7716, order 100%, 143/144, gate steady. NOT fully flipped: the image ALSO
keeps an UNCALLED PvUefiGoneVirtual thunk (@0x552a, 5B `jmp EfiGoneVirtual`) that survives --gc-sections
there but ours (full -D redirect) drops -> a +5 residual; reproducing an uncalled-but-kept external
wrapper vs our --gc-sections is the open micro-issue (plus a +5/-5 pair around DxeInitialize). Module is
order-complete + behaviour-correct; residual is diffuse GC/wrapper micro-differences.

G175 (lane4, 662405720c): the DxeInitialize +5/-5 was NOT GC/section-grouping -- it was ONE misplaced
function. PvUefiKernelPageTablesChangeHandler (5B `jmp PvUefiKernelPageTablesEnabled`) is emitted EARLY
in the image (between VirtualAddressChange and ReadyToBoot); G174 left it STATIC so it emitted lazily
after DxeInitialize. It is <5 insns so targetorder EXCLUDED it and reported 100% while it was misplaced
(LESSON: targetorder's tiny-fn exclusion hides misplaced <5-insn thunks; check them by direct image-addr
mapping). Fix: make it external, define right after PvUefiRuntimeCreateVirtualEvent (VAChange is CVE's
event-handler callee, so order becomes CVE, VAChange, KernelPageTables, ReadyToBoot = image). Resolved
the +5/-5; module-wide shift now UNIFORM +5. After G175 the SOLE residual is the uncalled PvUefiGoneVirtual
thunk (@image 0x552a, 5B `jmp EfiGoneVirtual`): verified NOTHING references it (no rip lea/mov, no
.data 8B/4B pointer -- vtables here are literal, so a literal scan is valid), so the image keeps it via
section-grouping/GC, which our --gc-sections drops. Parked (would need a KEEP/root; the image has no
actual reference to replicate). KEY: once order is 100% and shift is UNIFORM, the byte-diff count does
NOT drop by fixing +N/-N swings (a displacement off-by-5 is still a differing byte); only driving the
shift to ZERO (keeping that thunk) flips the module. So the uniform +5 = ~7.7k differing bytes, all from
one unkeepable 5-byte thunk.

G176 (lane4, c1437f99db): the thunk WAS keepable -- __attribute__((used, retain)) sets SHF_GNU_RETAIN so
lld --gc-sections keeps the section with NO reference and no added code (pinned clang 24 accepts retain;
edk2 compiles ELF x86_64-pc-linux-gnu, so it applies -- would be a no-op for COFF). Added a runtime-
instance-only TU PvUefiGoneVirtualRuntime.c: `BOOLEAN EFIAPI __attribute__((used,retain)) PvUefiGoneVirtual
(VOID){ return EfiGoneVirtual(); }` with a leading `#undef PvUefiGoneVirtual` (undoes B71's -D macro for
THIS TU so it defines the real symbol; other TUs keep the macro -> their 14 calls still go to EfiGoneVirtual
direct). Listed after PvUefiConfidential.c in PvUefiRuntimeLib.inf -> seats at the image's 0x552a (between
PvUefiRequestInPlace and _DriverUnloadHandler), byte-exact 5B `jmp EfiGoneVirtual`. PvUefiRuntimeDxe 7716
-> 762 bytes, 144/145 fns exact, order 100%, gate {98,7,14}. SOLE residual = PvUefiRuntimeRegister's xorl
scheduling (handed to lane5/varbeam). LEVER: used+retain keeps an uncalled image-only function through
--gc-sections -- the clean way to reproduce a kept-but-unreferenced thunk. [[oz-inlining-linkage-lever]]

KEY DISTINCTION the old note missed: constant-0 in the SAME TU as callers -> IPSCCP folds 0 into them
and DCEs the ~65 doorbell branches (the regression this note feared). constant-0 in a SEPARATE opaque
TU (no LTO) -> callers can't see the constant, branches SURVIVE, AND the body is the image's 3-byte
form. So "don't align to constant-0" was only true for the same-TU case.

FIX: base+runtime PvUefiGoneVirtual = `return (BOOLEAN)(0)` with __attribute__((noinline)) in its OWN
file GooglePkg/Library/PvUefiLib/PvUefiGoneVirtual.c (#ifndef PVUEFI_INSTANCE_CRYPT), listed AFTER
PvUefiConfidential.c in PvUefiLib.inf + PvUefiRuntimeLib.inf; crypt keeps PvUefiGoneVirtualCrypt.c
(G145, same idea). Gate stayed 26 (branches survived -> every consumer's exact count unchanged).
BEHAVIOUR: GoneVirtual is always FALSE in base+runtime, which is what the image does. mPvUefiGoneVirtual
/mGoneVirtual stay external (written by the runtime SVAM handler) so they don't GC. The macro
PVUEFI_GONE_VIRTUAL is no longer used by GoneVirtual (the stub returns a literal 0). Related:
[[emission-order-lever-and-failed-build-caveat]], [[pvuefilib-object-split-design]],
[[oz-inlining-linkage-lever]].
