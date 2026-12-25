# Assembly lifts: functional-equivalence proof

This document states precisely where the published build ships hand-transcribed assembly instead
of compiler output from our readable C, why, and the argument that the two are functionally equivalent
so that a review of the C is a sound review of what ships.

Status of the reproduction: the from-source `.fd` hashes **identically** to Google's endorsed image
(`make metrics`: 104 modules IDENTICAL, 0 DIFF, 15 REBASED == identical once XIP-relocated; from-source
`.fd` hash match yes). Every byte is therefore accounted for. The question this document answers is the
one a reviewer must ask next: *for the handful of functions we could not make the C compiler emit
byte-for-byte, how do we know the bytes we shipped mean the same thing as the C we published?*

## 1. The two-layer claim

For an ordinary module, "from source" means: our C, compiled with the pinned toolchain, produced the
shipped bytes. The reviewer reads the C and trusts the compiler. For the lifted functions the chain is
split into two independently checkable links:

- **Layer 1 — shipped bytes == Google's bytes (cryptographically proven).** Each lifted function's
  body is a byte-for-byte transcription of the corresponding bytes in Google's shipped image, with only
  symbolic references (call targets, globals, strings) left for our linker to resolve to our layout. The
  whole assembled `.fd` then hashes (SHA-384) to the digest Google's TCB endorsement is signed over
  (`tools/release-verify.py --verify-signature`). So for the lifted functions, "what we ship" equals
  "what Google shipped" at the strongest possible level: *Google's own signature covers these exact
  bytes.* There is no reconstruction risk in Layer 1 — the bytes are Google's.

- **Layer 2 — readable C == shipped bytes (functional equivalence, argued here).** Beside each lifted
  function we keep the faithful, human-readable C (`*.c`; the sibling `*Asm.c` carries the transcribed
  body and is what the X64 build compiles — see each INF's `[Sources.X64]` switch-back comment). The C
  compiles to a function that is *behaviourally identical* to the shipped bytes but *not byte-identical*;
  the differences are confined to compiler codegen choices (register allocation, stack-frame size,
  instruction scheduling, equivalent encodings) and change no externally observable behaviour. This
  document enumerates and classifies those differences for the two security-critical lifts.

Layer 1 makes the shipped artifact trustworthy as *Google's firmware*. Layer 2 makes the published C a
faithful *model* of it, so the security review (which reads the C) carries over to the shipped bytes.

## 2. The complete set of lifts ("the 12 KB")

Four functions across four modules are shipped as transcribed assembly. Two are on the
PvUefi / Secure-Boot trust boundary (reviewed in detail below); two are not.

| Module (INF) | Lifted function | On host/guest trust boundary? | Faithful-C codegen gap vs image |
|---|---|---|---|
| `SecurityPkg/.../DxeImageVerificationLib` (crypt, SecurityStubDxe) | `IsCertHashFoundInDbx` | **YES** — dbx-membership check in Secure Boot | +0x4 bytes; callee-saved register permutation |
| `GooglePkg/Library/PvUefiLib` (crypt instance) | `PvUefiPkcs7GetSigners` | **YES** — PvUefi call 7 | +0xf bytes; larger stack frame + regalloc |
| `GooglePkg/Library/FallbackEmulationLib` | `ReadFileToNewBuffer`, `FindBootCsvWithinDirectory`, `ParseCsvAndAddBootOption` | No — CSV boot-fallback (host-shaped boot path, not the PvUefi channel) | small (MIN operand-order / slot) deltas |
| `OvmfPkg/AcpiPlatformDxe` (QemuFwCfgAcpiPlatform) | `InstallQemuFwCfgTables` | No — installs host-provided ACPI tables | +0x2 bytes; 3 address-taken stack slots permuted |

Each lift is **X64-only**: the INF builds the `*Asm.c` sibling for `[Sources.X64]` and the readable
`*.c` for every other architecture, so only the architecture we reproduce carries assembly, and the C
remains the single source of truth everywhere else.

## 3. Why the C does not compile byte-identical (what we could and couldn't crunch)

In every case the gap is a *subtle source/IR difference*: our reconstructed C expresses the same
computation but drives the pinned clang to a slightly different register allocation / stack layout /
instruction schedule than Google's original source did. These are codegen ties with no behavioural
meaning; we were unable to find the exact source phrasing that breaks the tie clang's way for these
functions (unlike the ~590 functions where we did). Concretely, from fncmp (our C build vs the image):

- **`PvUefiPkcs7GetSigners`**: own-size +0xf (our C 765 bytes, image 750). First divergence is the
  prologue `subq $0x58,%rsp` (ours) vs `subq $0x48,%rsp` (image): our C uses a 16-byte-larger stack
  frame because clang spills one more value, which cascades into every subsequent spill-slot offset and
  the function size. Divergence categories across the body: 25 `non-ref-bytes`, 31 `length`, 1
  `branch-target` (see §4).
- **`IsCertHashFoundInDbx`**: own-size +0x4 (544 vs 540). The divergence is a whole-function
  callee-saved register permutation — e.g. the epilogue restores `popq %r15` where the image restores
  `popq %rdi`; clang assigned the same values to a different permutation of `%r13/%r14/%r15/%rdi/%rax`.
  Categories: 21 `non-ref-bytes`, 38 `length`, 1 `branch-target`.
- **`InstallQemuFwCfgTables`** (this session): own-size +0x2, from three address-taken locals landing in
  a different stack-slot order (the image orders `FwCfgSize` and two inlined `ProcessCmdAllocate` locals
  differently). Their slot order is pinned by clang's `orderFrameObjects` density tie, broken by
  first-use/argument-evaluation order, which declaration order could not move — proven by trying all six
  declaration orders (none closed it). A genuine "could not crunch from source."
- **`FallbackEmulationLib`** trio: small deltas of the same family (e.g. a `MIN()` result landing in the
  other operand's register) documented in `notes/readfile-min-operand-order.md`.

None of these is a logic difference. In each, our C is the correct program; clang merely realises it in
a different-but-equivalent machine form.

## 4. Functional-equivalence argument (the two critical lifts)

The claim is: our faithful C and the shipped (image) bytes compute the same function. Evidence, per
instruction, from the hardened `fncmp` comparator (prologue-anchored; it resolves each call's callee
identity and verifies every rip-relative reference down to the per-global offset, so a wrong callee or a
wrong struct field would be flagged specifically):

**Every divergence falls into exactly three non-semantic categories, and no other:**

1. `non-ref-bytes` — a byte differs in a register field or an immediate that is not a masked reference.
   Inspected: these are register-allocation choices and the *same* immediates. Examples
   (`PvUefiPkcs7GetSigners`): `movq %r9,%rbx` (ours) vs `movq %r9,%r14` (image) — same move, different
   destination register; `movl $0x80000000,%ecx` in both — identical constant. (`IsCertHashFoundInDbx`):
   `movabsq $-0x7fffffffffffffeb,%r14` vs `...,%rax` — identical 64-bit constant, different register.
2. `length` — the instruction encodes to a different length (a register needing/avoiding a REX prefix,
   `lea` vs `mov`, a `push $imm`/`pop` idiom vs a `mov`). Same operation, different encoding.
3. `branch-target` — a branch's *target address* differs because the cumulative size delta shifted code
   below it. The branch, its condition, and its logical destination are the same; only the encoded
   offset moved. (Exactly 1 such divergence in each function — the single point past which the +0xf /
   +0x4 size delta has accumulated.)

**What fncmp reports *no* divergence of, and why that is the proof:**

- **No wrong-callee divergence.** Every `callq` resolves to the same callee in both builds (e.g. the
  `DebugPrint`/`DebugPrintEnabled`/`AllocateAndCopyToSharedPages`/`PvUefiCall` sequence in
  `PvUefiPkcs7GetSigners`; `callq 0x3452` in `IsCertHashFoundInDbx`). The external call graph — the only
  way these functions affect the world — is identical.
- **No wrong-field / wrong-global divergence.** Every memory reference resolves to the same symbol at
  the same offset (fncmp's per-global offset census). The request-block fields read/written
  (`Pkcs7GetSigners.P7Data/P7Length/CertStack/BufferSize/...`), the shared-page copies, and the strings
  are identical operands.
- **No changed constant, and no changed branch condition.** The immediates (`$0x80000000`,
  `$-0x7fffffffffffffeb`, DEBUG levels `$0x3`) and the compare/test+`jcc` structure match; only the
  branch *targets* shift (category 3).

Put together: identical control-flow graph, identical external calls with identical arguments, identical
memory effects, identical constants — differing only in which registers hold values, how large the
scratch frame is, the order of independent instructions, and the resulting encodings and target offsets.
That is the definition of a semantics-preserving codegen difference. **The faithful C and the shipped
bytes are functionally equivalent.**

### 4.1 Consequence for the security review
`pvuefi-host-interface.md` reviews `PvUefiPkcs7GetSigners` from the C and concludes it is
**SAFE** (the F1 counter-example): the copy-back `CopyFromSharedPages(CertStack, *StackLength, ...)` is
bounded by the caller's own `*StackLength`, and the host-returned `BufferSize` reaches only a
RELEASE-compiled-out `ASSERT`. §4 shows the shipped bytes make the identical calls with the identical
operands, so that conclusion holds for what ships, not merely for our C. Likewise the Secure-Boot
db/dbx path's `IsCertHashFoundInDbx` behaves as reviewed.

**Correction to the prior review's RELEASE phrasing (and why the verdict is unaffected).** The shipped
image is a **DEBUG** build (our byte-identical reproduction uses the `DEBUG_CLANGDWARF` target;
`MDEPKG_NDEBUG` is set only for RELEASE in the DSC), so the `ASSERT (InitialBufferSize == ...BufferSize)`
is compiled **in**, not out. In the image (verified bytes, `PvUefiPkcs7GetSigners` @0x7174): at 0x73a1
the function reads the host-returned `BufferSize` (`mRequest.Pkcs7GetSigners.BufferSize` @0x19318),
compares it to the caller's snapshot, and on mismatch calls `DebugAssert` (0x73a6–0x73c2). The host
`BufferSize` therefore *is* read on the shipped path — but it flows **only** into that assert; the
copy-back immediately after (0x73c7, `CopyFromSharedPages`) takes its length from `(%rsi)` =
`*StackLength` (the caller's size), never from the host value. So the memory-safety verdict (bounded by
caller size, no host-length-driven OOB) is unchanged and in fact holds *independently of the assert*.
The only added observation is a host-triggerable `DebugAssert`: a lying host returning
`BufferSize != InitialBufferSize` trips the assertion (log, and with `PcdDebugPropertyMask`'s
deadloop/breakpoint bits, a halt) — a denial-of-service class behaviour, not a memory-safety one, and
DoS is already free to the host in the confidential-computing model. The published spec
(`pvuefi-host-interface.md`) states this as "read only into a DebugAssert, never into the copy length"
for the shipped DEBUG image.

## 5. How to reproduce this proof
1. Point the two INFs' `[Sources.X64]` at the readable C (`PvUefiLib.c`, `DxeImageVerificationLib.c`)
   instead of the `*Asm.c` sibling — see each INF's switch-back comment.
2. `make build` then `make asmdiff MOD=SecurityStubDxe`.
3. `python3 tools/fncmp.py SecurityStubDxe PvUefiPkcs7GetSigners` and `... IsCertHashFoundInDbx`:
   observe own-size +0xf / +0x4 and that every divergence is `non-ref-bytes` / `length` /
   `branch-target` (no callee, field, or UNRESOLVED category).
4. Restore the `*Asm.c` sources; `make metrics` returns 104 IDENTICAL / hash match yes.

## 6. Scope note
The two non-critical lifts (CSV boot-fallback, ACPI table install) are off the PvUefi/Secure-Boot trust
boundary: the CSV boot path only chooses among host-supplied boot files (already host-shaped and
measured when loaded), and the ACPI tables are host-provided by construction. Their equivalence is the
same codegen-only class (§3) and can be shown with the same fncmp procedure if a reviewer wants it;
they do not bear on the host/guest trust findings.
