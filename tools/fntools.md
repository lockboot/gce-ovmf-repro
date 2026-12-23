# Function-level analysis tools (fnbound / fnlint / linemap)

Three read-only tools that pair the **target** image's functions to our **built** functions by
*evidence* (not position) and surface likely source-form differences and `__LINE__` shifts. Built to
stop the recurring dead-ends from mis-bounded / mis-paired functions (SetMode, QueryVariableInfo, PEI
GetVariable, Tcg2Dxe's 271-insn window, ConfidentialComputingGuestHas, GetPciInfo) and to mechanize the
hand-found source-form patterns (EFIAPI vs SysV, je/js, FixedPcd cell vs immediate, VOID vs status).

All three reuse `gapaudit.py` internals (PE reader, `.map` units, cached `llvm-objdump`, `abi_guess`,
module/GUID lookup); `fnlint` and `linemap` reuse `fnbound.collect()`. No existing tool is modified.
Run with `python3 -I tools/<tool>.py <Module>[@GUID8]`. Reads `out/` and the FD image like the other
tools; `@GUID8` selects one copy of a duplicated module (CpuMpPei/CpuDxe), resolved the same way
`gapaudit`/`compare.py` resolve it.

## fnbound MOD
Splits the target `.text` into **real functions** (prologue after ret/tail-jmp/int3-pad; call targets)
and pairs each with a built symbol by: its own `__func__` string (an EDK2 function loads its name as the
`%a` arg of `DEBUG("...%a Ln%d",...)`/asserts -> name recovered directly from `.rodata`; conf 1.00),
else shared strings/constants (conf < 1). Coalesces fragments that resolve to the same `__func__`
(internal tail-jmp to a shared epilogue). Flags `!! WINDOW MAY MERGE` when one detected window cites two
different built-symbol names each as a repeated `__func__` (two functions the boundary pass failed to
split). Self-test: splits `PvUefiPei` GetVariable (0x89cb7d) / GetNextVariableName (0x89cd59) and the
`Tcg2Dxe` PortIOCall / PvUefiCall (0x50ef) windows that gapaudit merged.
Limitation: large jump-table functions (e.g. `BasePrintLibSPrintMarker`) can over-split at internal
`jmp`+prologue patterns; the extra fragments resolve to the same name where a `__func__` exists.

## fnlint MOD [FN=Name]
For each paired function (conf >= 0.5) reports source-form hints, each with the evidence address:
calling convention (ms_abi/EFIAPI vs SysV, from `abi_guess` + prologue saves + shadow frame);
status-test branch je/jne vs js/jns after a test/cmp (`== EFI_SUCCESS` vs `EFI_ERROR` sign test);
constant loaded from a `.rodata` cell vs inlined immediate (PcdGet/FixedPcdGet); return value in rax vs
VOID; frame-size and callee-saved-push deltas; and a call-site **count** delta (helper inlined vs
out-of-line / extra-missing call). Call-name *order* is intentionally not diffed (target library callees
often lack a `__func__` to resolve, so it would be noise). Self-test: flags the calling-convention
mismatch class (SecurityStubDxe/Tcg2Dxe/DxeCore target-sysv-vs-built-ms_abi -- the same signature as the
`PvUefiRuntimeDxe` EFIAPI-helper fix) and the `TdxDxe` je/js status-branch (TdIsEnabled).

## linemap MOD
Every `__LINE__` the image embeds, target vs built, call-anchored so stray immediates are not counted:
DebugAssert sites grouped by `__FILE__` basename (full path in `rcx`, line in `edx`/`push;pop rdx`); and
`DEBUG("...%a Ln%d...")` sites grouped by `__func__` (format in `rdx`, name in `r8`, line in `r9d`). Per
group it aligns the lines in order and prints the first divergence and the offset (target - built =
lines Google inserted above). Self-test: `PvUefiRuntimeDxe` -> SetMode `__func__` line 878 (target and
built), PvUefiLib.c asserts [392,423,425,503,504,524], and PvUefiRuntimeDxe.c first assert Ln133 (the
Initialize event-registration asserts). Note: it also surfaced that the image names the function
`InitRequest` where our symbol is `PvUefiInitRequest` (same lines 812/838).
