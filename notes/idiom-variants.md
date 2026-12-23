# Idiom variants: tools/variants.py harness + first results

## Harness

    python3 -I tools/variants.py capture <Module> <Function> [--target-range S-E]
    python3 -I tools/variants.py extract <Module> <Function>          # print the function's source
    python3 -I tools/variants.py gen     <Module> <Function> <dir> [--body FILE] [--loose] [--no-probes]
    python3 -I tools/variants.py run     <Module> <Function> <dir> [--show N] [--recapture]

Needs a finished `make build` (out/<snap>/<Module>.{efi,map} and edk2/Build). Never writes to edk2/.

- **capture** finds the function's object in the module .map, asks make for that object's exact clang
  command (`make -n -B` on the generated GNUmakefile, inside goog-edk2:build) and snapshots everything a
  sweep needs into `out/variants/ctx/<Module>.<Function>/`: the command, the DEBUG_DIR headers
  (AutoGen.h), the source, the built object, the built .efi/.map, the target .efi and the target range
  (fnbyname-style estimate, or `--target-range`). A concurrent `make build` (CLEAN=1 wipes Build/ and
  out/) does not break a sweep after capture. `run` captures by itself the first time.
- **run** compiles `_orig` (the snapshot, unmodified) plus every `*.c` in `<dir>` in one container.
  A variant is either a full .c file (has `#include`) or the replacement text of the function definition,
  optionally preceded by file-scope declarations (e.g. an `extern` a variant needs). The scratch copy
  lives in `out/variants/<run>/<variant>/`; the command differs from the build's only in the source and
  -o paths, -I of the snapshot headers, `-iquote <original dir>` and `-f{macro,debug}-prefix-map` back to
  the original directory (same `__FILE__`). CRLF line endings are kept. CLANGDWARF has no `-flto`
  (capture refuses if a command has it), so object bytes are final bytes modulo relocations.
- **Gate**: `_orig`'s function bytes must equal our built .efi's outside relocation fields and equal the
  build's object exactly. Passes for TrEEAcpi.TpmMeasureAndLogData, PlatformPei.InitializePlatform
  (PEI/XIP) and Tcg2Dxe.DriverEntry. A failure prints a loud banner and exits 1.
- **Ranking** against the target: `bytes` (same length, equal outside the variant's relocation fields;
  the strongest check), `insn` (normalized listings equal, as fndiff.sh), `imm` (equal with immediates and
  displacements masked too, so only `__LINE__`/offsets differ), `sim` (difflib ratio), insn count, frame
  size. Report in `out/variants/<run>/report.txt`, target-vs-variant diffs in `<run>/<variant>.diff`.
- **gen** writes one variant per (if-site, rewrite): `swap` (negate the condition and swap the blocks:
  EFI_ERROR polarity, ==/!=), `unelse` (drop the else after a then-block that returns), `elseify` (the
  reverse), `invert` (`if (C) {A; return}` REST -> `if (!C) {REST}` A), all semantics-preserving.
  Probes (`expect0/expect1`, `__builtin_expect` on one condition) are not Google candidates; they show
  whether a block's placement responds to branch probability at all. `--loose` adds `eqsucc`
  (`EFI_ERROR (S)` -> `S != EFI_SUCCESS`), which is not equivalent: warnings are positive codes.
  Spelling-only changes (`P == NULL` vs `!P`, `EFI_ERROR (S) == FALSE`) produce the same IR, so gen
  skips them.

## TrEEAcpi TpmMeasureAndLogData: MATCHED (byte-exact), and the cause was semantics, not idiom

The 12-instruction residual (frame 0x68 vs 0x58, CC leg placed cold) comes from a missing condition,
not from block placement. The target's CC leg ends with `cmpb $0x0, <const byte>(%rip); je`. Only when
that byte is non-zero does it call Tpm20MeasureAndLogData. Otherwise it returns the **Cc leg's status**,
which G60 currently throws away. The byte (target 0x4270) sits in the read-only data that follows the
code in .text, and its value is 0x01. That matches a library FixedAtBuild/FeatureFlag BOOLEAN PCD
(`extern const BOOLEAN _gPcd_FixedAtBuild_X`, which a library cannot constant-fold) set to TRUE. The
image does not record the PCD's name.

Variants (out/variants/src/treeacpi/, run out/variants/TrEEAcpi.TpmMeasureAndLogData.treeacpi):

| variant | result |
|---|---|
| _orig (G60: Cc status dropped, Tpm20 unconditional) | 126 insns, frame 0x58, not a match |
| v01 Cc status kept, Tpm20 still unconditional | identical to _orig (the dead store is removed) |
| v02 `Status = Cc..; if (FLAG) { Status = Tpm20..; }` inside `if (!EFI_ERROR)` | **byte-exact** |
| v03 same as v02, polarity swapped (`if (EFI_ERROR) {Tpm20/12} else {Cc..}`) | **byte-exact** |
| v04 same as v02, early return from the CC leg and no else | **byte-exact** |
| v05 `if (!FLAG) return Status; return Tpm20(..);` | **byte-exact** |
| v06 FLAG as a non-const `extern BOOLEAN` | **byte-exact** (same code; only the data placement would differ) |

Matching body (v02). FLAG stands in for the PCD; a real fix needs a PCD in SecurityPkg.dec, the
library INF's [Pcd] section and the DSC value TRUE. This changes a shared library, so it is the
integrator's decision.

    Status = gBS->LocateProtocol (&gEfiCcMeasurementProtocolGuid, NULL, (VOID **)&CcProtocol);
    if (!EFI_ERROR (Status)) {
      Status = CcMeasureAndLogData (CcProtocol, PcrIndex, EventType, EventLog, LogLen, HashData, HashDataLen);
      if (FLAG) {
        Status = Tpm20MeasureAndLogData (PcrIndex, EventType, EventLog, LogLen, HashData, HashDataLen);
      }
    } else {
      Status = Tpm20MeasureAndLogData (...);
      if (EFI_ERROR (Status)) {
        Status = Tpm12MeasureAndLogData (...);
      }
    }
    return Status;

## What each idiom did to layout (TrEEAcpi sweep, gen on v02 and on _orig)

- swap / unelse / elseify / invert / early return: **no effect at all**. Every structural
  rewrite gave byte-identical code. At -Oz, SimplifyCFG and block placement canonicalize the CFG before
  layout, so if/else order, early return vs else, and nesting are not what the image shows us.
- `__builtin_expect` probes: a large effect (sim from 1.000 down to 0.27-0.84, frame 0x58<->0x68). So
  placement and register choice do respond to branch weights. Branch weights come from the semantics:
  which calls sit on which path, cold calls (DEBUG/ASSERT -> noreturn/cold), loop structure.
  They do not come from the source's textual order.
- `eqsucc` (`== EFI_SUCCESS` in place of `EFI_ERROR`): a real change (sign test vs zero test; the status
  value stays live differently). This is a candidate Google habit, but it is not equivalent, so treat it
  as a behaviour hypothesis.

Takeaway for lanes: when a function is "semantically identical but laid out differently", check the
semantics first: a dropped status, a missing condition or global read, a different value returned
on one path. Pure idiom rewrites changed nothing here. Use the probes to find which branch's weight
is off, then look for the source construct that would give it that weight.
