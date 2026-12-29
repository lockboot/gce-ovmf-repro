# Assembly lifts: functional-equivalence proof

This document states precisely where the published build ships hand-transcribed assembly instead
of compiler output from our readable C, why, and the argument that the two are functionally equivalent
so that a review of the C is a sound review of what ships.

Status of the reproduction: the from-source `.fd` hashes **identically** to Google's endorsed image
(`make metrics`: all modules IDENTICAL, from-source `.fd` hash match yes). Every byte is therefore
accounted for. The question this document answers is the one a reviewer must ask next: *for the handful
of functions we could not make the C compiler emit byte-for-byte, how do we know the bytes we shipped
mean the same thing as the C we published?*

**Headline for a security reader: every function that is or was an assembly lift sits on the
host/guest trust boundary, so the equivalence argument below is load-bearing until each is un-lifted.**
Two of the original six -- the Secure-Boot crypto pair `IsCertHashFoundInDbx` and
`PvUefiPkcs7GetSigners` -- now build byte-identically from the readable C (PATCHES.md G270), so for them
"review the C = review what ships" holds at the strongest level the compiler can give. The remaining
four still ship as asm and are themselves on the boundary (see 2): they parse and act on host-supplied
input -- the host's ACPI loader program (`InstallQemuFwCfgTables`) and attacker-controlled disk/CSV
contents (the FallbackEmulationLib trio) -- which is the memory-safety attack surface itself. A
memory-safety defect in one of these parsers cannot be reviewed in readable C while the function ships
as asm, so un-lifting the remaining four is a security priority, not a cosmetic one.

## 1. The two-layer claim

For an ordinary module, "from source" means: our C, compiled with the pinned toolchain, produced the
shipped bytes. The reviewer reads the C and trusts the compiler. For the lifted functions the chain is
split into two independently checkable links:

- **Layer 1 - shipped bytes == Google's bytes (cryptographically proven).** Each lifted function's
  body is a byte-for-byte transcription of the corresponding bytes in Google's shipped image, with only
  symbolic references (call targets, globals, strings) left for our linker to resolve to our layout. The
  whole assembled `.fd` then hashes (SHA-384) to the digest Google's TCB endorsement is signed over
  (`tools/release-verify.py --verify-signature`). So for the lifted functions, "what we ship" equals
  "what Google shipped" at the strongest possible level: *Google's own signature covers these exact
  bytes.* There is no reconstruction risk in Layer 1 - the bytes are Google's.

- **Layer 2 - readable C == shipped bytes (functional equivalence, argued here).** Beside each lifted
  function we keep the faithful, human-readable C (`*.c`; the sibling `*Asm.c` carries the transcribed
  body and is what the X64 build compiles - see each INF's `[Sources.X64]` switch-back comment). The C
  compiles to a function that is *behaviourally identical* to the shipped bytes but *not byte-identical*;
  the differences are confined to compiler codegen choices (register allocation, stack-frame size,
  instruction scheduling, equivalent encodings) and change no externally observable behaviour.

Layer 1 makes the shipped artifact trustworthy as *Google's firmware*. Layer 2 makes the published C a
faithful *model* of it, so a review that reads the C carries over to the shipped bytes.

## 2. The complete set of lifts

Four functions across two modules are shipped as transcribed assembly. **Both modules are on the
host/guest trust boundary**: they parse and act on host-controlled input (the host's ACPI loader program;
attacker-controlled disk/CSV contents), which is the memory-safety attack surface itself - see G19
(host-driven ACPI table loader) and G38 (host-enabled boot-loader selection from disk).

| Module (INF) | Lifted function(s) | On host/guest trust boundary? | Faithful-C codegen gap vs image |
|---|---|---|---|
| `GooglePkg/Library/FallbackEmulationLib` | `ReadFileToNewBuffer`, `FindBootCsvWithinDirectory`, `ParseCsvAndAddBootOption` | **Yes** - parses attacker-controlled file sizes, directory entries and CSV text (G38 shim-fallback) | -0x4 / -0xe / +0x0-but-3-insns (MIN operand-order, slot order, a synthesized-counter schedule) |
| `OvmfPkg/AcpiPlatformDxe` (QemuFwCfgAcpiPlatform) | `InstallQemuFwCfgTables` | **Yes** - executes the host's fw_cfg ACPI loader commands (parses host-controlled loader input) | +0x2; 3 address-taken stack slots permuted |

Each lift is **X64-only**: the INF builds the `*Asm.c` sibling for `[Sources.X64]` and the readable
`*.c` for every other architecture, so only the architecture we reproduce carries assembly, and the C
remains the single source of truth everywhere else.

### Formerly-lifted, now byte-identical from C (PATCHES.md G270)
- **`IsCertHashFoundInDbx`** (DxeImageVerificationLib, SecurityStubDxe) - the dbx-membership check in
  Secure Boot. The reconstruction had the wrong control-flow graph; once the C matched the image CFG
  (the `X509GetTBSCert`-failure path returns `EFI_SUCCESS`, `HashCtx` freed inline on the hash-op
  failure path, shared exits) clang produced the exact bytes, including the register permutation and the
  `leaq -0x13(%rax)` constant-derivation that the old analysis mistook for an unbreakable regalloc tie.
  The CFG fix also corrected the *modeled behaviour*: the published C had been fail-closed on an
  unextractable TBSCertificate, while the image is fail-open (`EFI_SUCCESS`, `*IsFound == FALSE`).
- **`PvUefiPkcs7GetSigners`** (PvUefiLib crypt instance, SecurityStubDxe) - PvUefi call 7. The CFG
  already matched; the residual was a leftover steering hack (`__asm__ ("" : "+r" (StackLength))`) that
  biased `StackLength` into `rbx` and spilled `P7Length`. Deleting that one pin makes clang allocate
  exactly as the image does.

Both asm siblings (`DxeImageVerificationLibAsm.c`, `PvUefiLibAsm.c`) are deleted and their INFs collapse
to a single `[Sources]`.

## 3. Why the remaining C does not compile byte-identical

In each remaining case the gap is a *subtle source/IR difference*: our reconstructed C expresses the
same computation but drives the pinned clang to a slightly different register allocation / stack layout /
instruction schedule than Google's original source did. These are codegen ties with no behavioural
meaning; we have not yet found the exact source phrasing that breaks the tie clang's way (unlike the
~590 functions - now including the two former boundary lifts - where we did).

- **`InstallQemuFwCfgTables`**: own-size +0x2, from three address-taken locals landing in a different
  stack-slot order (the image orders `FwCfgSize` and two inlined `ProcessCmdAllocate` locals
  differently). Their slot order is pinned by clang's `orderFrameObjects` density tie, broken by
  first-use/argument-evaluation order, which declaration order could not move (all six declaration
  orders tried).
- **`FallbackEmulationLib`** trio: small deltas of the same family - a `MIN()` result landing in the
  other operand's register (`ReadFileToNewBuffer`, `notes/readfile-min-operand-order.md`), a slot-order
  shift (`FindBootCsvWithinDirectory`), and a 3-instruction schedule of a clang-synthesized modulo-10
  counter at a loop latch (`ParseCsvAndAddBootOption`, not reachable from source statement order).

None is a logic difference. In each, our C is the correct program; clang merely realises it in a
different-but-equivalent machine form. The CFG-first method that closed the two boundary lifts (read the
shipped bytes, reconstruct the actual control-flow / register-pressure story, then write the C that
clang lowers to it) is the recommended approach for closing these too.

## 4. Functional-equivalence argument (the remaining off-boundary lifts)

The claim is: our faithful C and the shipped (image) bytes compute the same function. Evidence, per
instruction, from the hardened `fncmp` comparator (prologue-anchored; it resolves each call's callee
identity and verifies every rip-relative reference down to the per-global offset, so a wrong callee or a
wrong struct field would be flagged specifically):

**Every divergence falls into exactly three non-semantic categories, and no other:**

1. `non-ref-bytes` - a byte differs in a register field or an immediate that is not a masked reference
   (register-allocation choices and the *same* immediates).
2. `length` - the instruction encodes to a different length (a register needing/avoiding a REX prefix,
   `lea` vs `mov`, a `push $imm`/`pop` idiom vs a `mov`). Same operation, different encoding.
3. `branch-target` - a branch's *target address* differs because the cumulative size delta shifted code
   below it. The branch, its condition, and its logical destination are the same; only the encoded
   offset moved.

**What fncmp reports *no* divergence of, and why that is the proof:** no wrong-callee divergence (every
`callq` resolves to the same callee in both builds); no wrong-field / wrong-global divergence (every
memory reference resolves to the same symbol at the same offset, per fncmp's per-global offset census);
and no changed constant or changed branch condition. Identical control-flow graph, identical external
calls with identical arguments, identical memory effects, identical constants - differing only in which
registers hold values, how large the scratch frame is, the order of independent instructions, and the
resulting encodings and target offsets. That is the definition of a semantics-preserving codegen
difference.

Because all four of these functions are on the host/guest trust boundary (they parse host-controlled
input), this argument **is** load-bearing for the host/guest security findings until each is un-lifted:
a reviewer reading the C for a memory-safety defect in one of these parsers is relying on Layer 2 to
carry that review to the shipped bytes. The divergence categories above establish behavioural
equivalence, but the goal remains to un-lift all four so the review reads the exact shipped bytes (as it
now does for the two Secure-Boot crypto functions).

## 5. How to reproduce this proof (and how the two boundary lifts were closed)
1. Point an INF's `[Sources.X64]` at the readable C (e.g. `FallbackEmulationLib.c`) instead of the
   `*Asm.c` sibling - see each INF's switch-back comment.
2. `make build MODULE=<consuming module>` (e.g. `MdeModulePkg/Universal/BdsDxe/BdsDxe.inf`), then
   `make asmdiff MOD=<module>`.
3. `python3 tools/fncmp.py <module> <function>`: observe the own-size delta and that every divergence is
   `non-ref-bytes` / `length` / `branch-target` (no callee, field, or UNRESOLVED category).
4. Restore the `*Asm.c` source if the function is still open; or, if `fncmp` reports EXACT (own-size
   +0x0), delete the `*Asm.c` sibling and collapse the INF to a single `[Sources]` - this is exactly how
   `IsCertHashFoundInDbx` and `PvUefiPkcs7GetSigners` were un-lifted (G270).

## 6. Scope note
The remaining lifts are on the trust boundary and their un-lifting is a security priority, not cosmetic.
`InstallQemuFwCfgTables` executes the host's fw_cfg ACPI loader program (G19), and the FallbackEmulationLib
trio parses attacker-controlled disk/CSV input (G38); both are memory-safety surfaces. "These inputs are
host-controlled anyway" is *not* a reason to discount them: a memory-corruption bug in the firmware
parsing that input would grant capability beyond merely controlling the input. The project goal is to
close all four so the whole image builds from readable C and every boundary function is reviewed as the
exact bytes that ship.
