# Where the readable C still differs from the image

Every module of `gce-ovmf-tdx-624ac419.fd` rebuilds byte-identically. Six functions get there only
through inline assembly transcribed from the image (a sibling `*Asm.c`, X64 only); built from the
readable C beside them, each still differs from the image. This file records, for each, what differs
and what has been tried, as the starting point for turning the assembly back into C.

Sizes are the C build's own size minus the image's; "divergent" counts differing instructions after
relocation (`tools/fncmp.py`). All six are behaviour-identical to the image as far as review found:
the differences are register choice, stack-slot order, instruction scheduling and block layout.

| Function | Module | C vs image | Divergent | Lift |
|---|---|---|---|---|
| InstallQemuFwCfgTables | QemuFwCfgAcpiPlatform | +0x2 | 1803 | G268 |
| FindBootCsvWithinDirectory | BdsDxe | -0xe | 143 | G267 |
| PvUefiPkcs7GetSigners | SecurityStubDxe | +0xf | 139 | G265 |
| IsCertHashFoundInDbx | SecurityStubDxe | +0x4 | 119 | G265 |
| ReadFileToNewBuffer | BdsDxe | -0x4 | 57 | G267 |
| ParseCsvAndAddBootOption | BdsDxe | 0 | 3 | G267 |

## InstallQemuFwCfgTables (OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpi.c)

8.4 KB with five `ProcessCmd*` helpers inlined. Two opposing whole-function effects net to +2 bytes:
the image keeps the loader-table cursor in `r12` (every `0xNN(%r12)` access needs a SIB byte, about
+90 bytes), ours keeps it in `r13` but has 53 more instructions of shuffling. Three address-taken
locals sit in a different order among the same stack offsets (`FwCfgSize` at `0xa0` in ours, `0xa8`
in the image). Tried: all declaration orders of ProcessCmdAllocate's locals and the top-level
`FwCfgItem`/`FwCfgSize` (no order reaches the image's slots; one moves the function to +5); register
pins at function, block and inner scope (each overshoots). Not yet tried: statement order inside the
inlined helpers, and matching the cursor register and the instruction count together.

## FindBootCsvWithinDirectory (GooglePkg/Library/FallbackEmulationLib)

Three linked differences: the directory-entry loop counts up in ours and down in the image (the source
already counts down, `Remaining--`; the direction is chosen by clang's loop strength reduction); the
"invalid" return value is in a different register, so the image shares one small exit jump among six
paths where ours does not; and clang merges one more pair of DebugPrint calls in ours (6 calls against
7; the DEBUG level checks match 9/9 and 10/10, so no statement is missing). The function must grow by
14 bytes. Tried: register pins (the shared exit forms but the DebugPrint merge then overshoots),
reduction tools (cvise only shrinks) and source-variant search (only unfaithful variants matched size).

## PvUefiPkcs7GetSigners (GooglePkg/Library/PvUefiLib, crypt instance)

Register pressure at the peak of the else-branch: the image packs eight values into callee-saved
registers, ours spills two (frame `0x58` against `0x48`), adding 15 bytes. Behaviour matches since
G256 (the size-query path returns without freeing the shared buffer, as in the image).

## IsCertHashFoundInDbx (SecurityPkg/Library/DxeImageVerificationLib)

Two opposing effects on one control-flow edge: the image sinks the `EFI_ABORTED` cleanup (`FreePool`)
after the loop (-7 bytes against ours) and spills `IsFound` (+3). Every source form tried moves one
without the other.

## ReadFileToNewBuffer (GooglePkg/Library/FallbackEmulationLib)

The callee-saved registers holding `File`, `Buffer` and `BufferSize` are rotated against the image.
Writing `MIN (FileSize, MaxSize)` with its operands swapped makes the result callee-saved as in the
image and takes the function from -4 to -3 bytes. The remaining 3 bytes come from how the exit paths
join (a return-value move chain), not yet reproduced.

## ParseCsvAndAddBootOption (GooglePkg/Library/FallbackEmulationLib)

Same size as the image; three instructions differ, all in loop bookkeeping: the image updates its
counters in the order `decl; incl; addq`, ours `incl; addq; decl`. Swapping `Index++, Ptr++` to
`Ptr++, Index++` in the dump loop fixes one of the three; the other two follow clang's loop strength
reduction and have not been reached from source.

## Other scaffolding

The README's caveats list the layout-only scaffolding that is also ours: the static-helper placements
(G263, G268), AutoGen line-count placeholder declarations (PvUefiLib.inf, BdsDxe.inf G266),
PvUefiRuntimeDxe's `.bss` symbol-ordering file (G241) and the 15 per-module library-order rules in
BaseTools. The full per-function history is in `notes/slop/residuals-history.md`.
