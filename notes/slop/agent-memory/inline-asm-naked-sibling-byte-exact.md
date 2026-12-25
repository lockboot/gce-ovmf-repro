---
name: inline-asm-naked-sibling-byte-exact
description: "How to force a function byte-exact via a naked inline-asm sibling .c (transcribe image bytes, symbolic refs); its gotchas (#line bracket, re-defined mergeable strings, .asciz newline); module IDENTICAL still needs link order"
metadata:
  type: project
  modified: 2026-12-25T20:24:25.279Z
---

Approach (lane1-approved track, "hacky, ours", separate from faithful-C reconstruction): to make a stubborn
non-exact function byte-identical, replace its body with inline assembly transcribed from the IMAGE bytes.

Recipe (proven on SecurityStubDxe: IsCertHashFoundInDbx 0x21c and PvUefiPkcs7GetSigners 0x2ee, both EXACT):
1. Add a SIBLING copy of the source file (DxeImageVerificationLib.c -> ...LibAsm.c); original stays unchanged.
   Point ONLY the relevant INF [Sources] at the sibling (for a shared multi-instance lib like PvUefiLib,
   only the instance the target module links -- PvUefiCryptLib.inf; other instances keep the original .c).
2. In the sibling, mark the function `__attribute__((naked))` and put the WHOLE body (prologue+epilogue) in
   one `__asm__ volatile (...)` block. Transcribe each image instruction; use SYMBOLIC refs so the linker
   computes our-layout displacements: `callq <callee>`, `leaq <global>(%rip)`, `sym+0xNN(%rip)` for struct
   fields (assembler handles the reloc-addend encoding). Branch targets -> local numeric labels (`1f`/`1b`).
   Keep indirect `callq *N(%reg)` literal. Validate standalone first: compile the naked fn alone in the
   container, `llvm-objdump -d` (at /opt/llvm-tools/bin inside goog-edk2:build; host has no llvm tools),
   diff mnemonics/offsets vs the image dump before touching the tree.
3. Resolve callee/data symbol names from the built obj's relocations: `readelf -rW <obj>` on
   .rela.text.<Fn> (system readelf works; llvm-readelf/objdump are container-only).

GOTCHA -- hand-transcribed struct-field offsets, and an fncmp blind spot (lane3, Pkcs7 mRequestWrapper,
2026-12-26): when the asm references a GLOBAL STRUCT at `sym+OFFSET(%rip)`, fncmp will report the
function EXACT even if your OFFSET is wrong, because it masks a rip-disp by resolving to the SYMBOL and
treats any same-symbol target as corresponding -- it does NOT check the offset. So a wrong-field (e.g.
every mRequestWrapper offset 4 too low) passes fncmp but shows up in compare.py as a raw-byte diff once
the dominating diffs are gone. VERIFY asm struct-field offsets against the module's own C functions: find
the SAME field accessed by a C function (fncmp-exact against the image) and match its resolved address,
rather than trusting fncmp alone. (Same family as lane4's AllocatePool push-4 lookalike: both are
good fncmp fixtures -- same-symbol/offset and identical-prologue twins.)

GOTCHAS (each cost a rebuild):
- __FILE__/__LINE__: removing the C body shifts line count AND the sibling's new filename changes __FILE__
  in the OTHER functions' ASSERT/DEBUG strings -> regresses them. FIX: bracket the sibling with
  `#line 1 "<origname>.c"` at the very top and `#line <N> "<origname>.c"` right after the function, where N
  reproduces the original's reported line there (mind any pre-existing embedded #line directives inside the
  body you're deleting). See [[crlf-edk2-files-edit-safely]] [[line-directive-realignment]]
  [[pvuefilib-linecount-shifts-all-consumers]].
- TU-local strings (.L.str.N) and .L__FUNCTION__: clang stops emitting them once the body is gone. Re-define
  them in the asm via `.section .rodata.str1.1,"aMS",@progbits,1` with IDENTICAL bytes; LLD merges them with
  the shared copies, so the final .rodata is unchanged (verified: gate held, no consumer regressed). A literal
  \n inside an inline-asm `.asciz` is consumed by the C compiler as a real newline (unterminated-string error)
  -- emit newline strings as `.ascii "..."` + `.byte 0x0a, 0x00`.
- Edit CRLF sibling via Python newline='' (never text mode).

LIMIT: this makes the FUNCTION byte-exact, not necessarily the MODULE. If all functions are byte-exact yet
`make compare` still shows DIFF (fncmp neighbors non-monotonic/UNRESOLVED), the residual is .text object/
function link ORDER -- a separate WorkspaceCommon.py _b16 track (keys on library BaseName, not obj filename,
so the rename doesn't break it), not fixable by function-body asm. SecurityStubDxe hit exactly this: 306/306
exact, module still DIFF (ndiff 68718->4127) on pre-existing order (mis-orders even untouched
UefiMemoryAllocationLib). See [[displacement-dominates-diff-modules]] [[text-order-is-object-level]]
[[securitystubdxe-layout]] [[override-table-order-workflow]].

LIMIT -- a naked body can REGRESS its C callers (lane3, BdsDxe FallbackEmulationLib, 2026-12-26):
making a function `naked` strips the body clang infers function attributes from (memory(...)/argmemonly
/etc.), so at every call site in a C CALLER clang assumes worst-case and changes that caller's register
allocation / stack-slot layout, diverging from the image (built with the callee as full C). So asm-izing
a function can flip a previously byte-EXACT caller to DIFF. Seen: ReadFileToNewBuffer / FindBootCsvWithin
Directory / ParseCsvAndAddBootOption went EXACT, but their C callers EmulateFallbackShim (was EXACT G257
-> -0x11/177div) and ProcessCsv (-> +0x2/13div) regressed; divergences are regalloc/stack-slot, NOT data
-target or __LINE__ (proven by A/B faithful-vs-asm clean builds + a rebuild with no #line). It cascades:
asm-izing those callers just moves the perturbation to THEIR callers. SecurityStubDxe escaped this only
because IsCert/Pkcs7's callers didn't depend on their callees' inferred attributes. BEFORE asm-izing,
check who calls the fn and whether they're byte-exact -- a leaf, or one whose callers are already
non-exact, is safe; otherwise the module may not reach IDENTICAL this way.
FIX (lane3, BdsDxe FallbackEmulationLib, 2026-12-26) -- restore the stripped attributes so callers
re-converge, without touching caller source. Dump the faithful C's optimised IR (irlab emit) to see what
clang inferred, then: (a) pointer-param captures/writeonly -> `__attribute__((noescape))` on the naked
def's params (gives captures(none)); (b) a RETURN-RANGE -> rename the naked body to <Name>Asm and keep the
original name as a `STATIC __attribute__((always_inline))` wrapper that forwards and re-asserts the range:
`{ EFI_STATUS S = <Name>Asm(args); if ((INTN)S > 0) __builtin_unreachable(); return S; }`. always_inline =>
no extra symbol, the call still emits to <Name>Asm's byte-exact slot. CRUCIAL: EFI_STATUS is UNSIGNED but
clang's inferred range is range(i64 INT64_MIN,1) = SIGNED <=0 (success 0 or high-bit errors), so the guard
must be signed `(INTN)S > 0`; unsigned `S > 0` means ==0 (too strong, wrong). This closed EmulateFallbackShim
/ProcessCsv: noescape alone fixed ProcessCsv, the range wrapper fixed EmulateFallbackShim -> all 5 EXACT.
Safe only if nothing OUTSIDE the TU calls the renamed fn (else the external symbol must keep its name).
There is no C spelling for writeonly/nofree; if a caller still diverges on those, irlab-compare its opt IR
to name the missing fact. Also: clang RENUMBERS .L.str.N
when bodies go naked, so re-emitted TU-local strings need FRESH names (.Lfbs_/.Lfbf_), not the originals
(else "symbol already defined"). Transcribe by ADDRESS (callq via callee-addr map, rip via content-match
to the obj strings) when regalloc/tail-merge makes the built reloc-dict order unreliable.
