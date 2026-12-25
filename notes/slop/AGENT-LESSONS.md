# Lessons from reproducing a binary-only edk2 image byte-for-byte

For whoever (person or AI agent) picks this up next: tracking a new Google release, or unwinding the
inline-asm lifts back into C. Distilled from the agents' memory notes (verbatim in `agent-memory/`) and
from what actually closed the last modules. Commit/entry ids (G255, B46, ...) refer to `notes/PATCHES.md`.

Setting: edk2-stable202302 plus Google's changes, CLANGDWARF DEBUG `-Oz`, a pinned 2026-07-17 LLVM
trunk snapshot, `-ffunction-sections -fdata-sections`, `--gc-sections`, no LTO. Every lesson below is
about that toolchain; some will not hold for another clang.

## 1. Method

- **Byte-exact is all or nothing.** Size-matching and "functionally equivalent" are proxies. One
  function a few bytes off shifts every function after it, so a module's differing-byte count is mostly
  displacement. Track the count of non-exact functions first; bytes collapse when it reaches zero, and
  if they do not, suspect the tools or the layout, not the code.
- **Trust one comparator, and test it.** `tools/fncmp.py` compares raw bytes after resolving each
  rip/call target independently. Masked comparisons (zeroing call targets and displacements) hid real
  differences more than once. Keep `tools/fncmp_test.py` green, and add a fixture for every new way the
  tool was fooled. Two it learned late: a same-shaped lookalike function at the same address (our
  AllocatePages against the image's AllocateRuntimePages, both `push $type; jmp`), and a reference to
  the right global at the wrong offset (zero-filled `.bss` looks identical at every offset).
- **Close the account on raw bytes.** `tools/blockers.py` says IDENTICAL only when the module's raw
  bytes equal the image's; everything else is listed (non-exact functions, order movers, displacement,
  data at a different address, section residue). When it said "IDENTICAL" with 59 bytes still
  differing, the cause was a real layout difference (AutoGen PCD order) that the tool then learned.
- **A "register tie" is often a behaviour difference.** Before calling a same-length register or slot
  difference cosmetic, trace each register back to the value it holds. TdxDxe's last "rdi/r14 tie" was
  a read into the wrong buffer (G260); a "4-byte .bss gap" was wrong struct offsets in hand-written asm;
  an "allocator order swap" was a call to the wrong allocator (G262). Each was a real fix.
- **Exact neighbours prove the source differs.** If one function in an object is off while everything
  around it is exact, the difference is in that function's source, not the toolchain.
- **Knife-edge results mean a compensating error.** If every faithful change to a function makes it
  worse, look outside the function (a caller, a declaration, a type) for something wrong in the
  opposite direction.
- **Port every fix to the faithful source.** Fixes found while working in an asm or hack copy
  (AllocateRuntimePages, the static-helper placement) must also go into the readable C, then be checked
  by pointing the INF back at the C.
- **Steer only from source.** No codegen flags, `-mllvm` options or toolchain changes in the build.
  Source-level hints are fine and labelled "(ours)" in `notes/PATCHES.md`.

## 2. What decides code bytes (clang `-Oz`)

- **Operand and statement order.** Scheduler and register ties break on source order: declaration order
  of locals (G259), the order of initialising statements for escaped locals (G255), `MIN(a, b)` versus
  `MIN(b, a)` (which value ends up callee-saved), and the operand order in a combined null check (one
  `sete/orb` sequence versus separate `je`s).
- **Types.** A `UINT32` local reading a `UINT64` constant makes clang read only the low dword (G153); a
  callee parameter typed `UINTN` that the callee truncates forces the caller to zero-extend and keep 64
  bits. A caller that clears `%al` before a SysV call means the callee is variadic.
- **Control flow is canonicalised.** `&&`, `||`, nested `if` and early returns often compile
  identically; do not spend time on guard spelling until the data flow matches.
- **ConstantHoisting** can be broken by a block-scoped constant pinned at each use (G233).
- **Pins** (fallback, labelled ours): `register T x __asm__("r14")` plus `__asm__("" : "+r"(x))` at a
  value's first definition seats a long-lived value; an empty asm barrier stops a hoist. Put the asm on
  the same physical line as the statement it pins, or every later `__LINE__` moves. Pins do not work on
  the address of a local, and a whole-function register permutation usually needs several pins at once.
- **A stack slot shared between a caller buffer and an inlined callee** means the callee took the
  buffer by pointer in the original source (G154).

## 3. What decides layout (function and data order)

- **Emission order within one object file** (most reliable model, from controlled experiments):
  functions referenced from external global initialisers (protocol vtables) come first, in reference
  order; then the rest in definition order, each followed by callees it pulls in; static functions are
  placed at their first reference; a function's slot is fixed when clang first creates it, at its first
  reference or its definition. `__attribute__((used))` forces creation at the definition.
- **Placing one function late** without moving source (G263, G268): make every early reference go
  through a `static` helper (static bodies are emitted at the end of the file), or give the functions
  their first reference in an unreferenced table appended after the last line. With `-fdata-sections`
  and `--gc-sections` the table itself is dropped at link time and costs no bytes.
- **Object order within a module** is the library link order, which BaseTools derives from the
  `[LibraryClasses]` graph. Adding or reordering `[LibraryClasses]` lines in an INF is the faithful
  lever; our BaseTools override table (`WorkspaceCommon.py`) is a fallback to be removed. Symbol
  ordering files work for small `.bss` runs but scramble a large `.text` (duplicate symbol names, packed
  placement); avoid them.
- **AutoGen PCD order**: module-own PCDs are emitted before library PCDs, and each library PCD is
  claimed by the first library that lists it. Declaring a PCD in the module INF moves it first (G266).
- **Behaviour can hide as layout.** A spurious extra probe, an extra allocation or a wrong memory type
  shows up as a size or order difference long before anyone reads it as a behaviour difference.

## 4. edk2 build-system levers

- **`__LINE__` in ASSERT and DEBUG** is part of the bytes. Any change in line count shifts every later
  assertion in that file and, for shared libraries, in every module that uses it. Keep edits
  line-neutral; use number-only `#line` directives on blank lines to realign; a header declaration costs
  zero lines where an in-file forward declaration costs one.
- **AutoGen.c line count** is set by the INF's declarations (each unreferenced `[Guids]`, `[Pcd]` or
  `[Protocols]` entry adds lines but no surviving bytes). Placeholder declarations, labelled ours,
  calibrate it when the image's line numbers prove a count but not the names (PvUefiLib.inf, G266).
- **A DSC PCD override must sit under the `[Pcds*]` section matching the DEC type** of that PCD, or
  BaseTools rejects it.
- **CRLF files.** Many edk2 and GCE files are CRLF. A Python text-mode read and write silently converts
  the whole file to LF and changes every byte; use binary mode or `newline=''`.
- **Commit messages** on the fork must be plain ASCII.

## 5. Inline-asm lifts (the last resort, and how to unwind them)

Six functions are naked inline assembly transcribed from the image (G265, G267, G268), each in a
sibling `*Asm.c` with the readable C beside it, built on X64 only. What it takes:

- Copy the file, mark the function `__attribute__((naked))`, put the whole body in one `__asm__`
  block, and use symbolic references (`callq Callee`, `leaq Global+0x10(%rip)`) so the linker fills
  addresses. Bracket the copy with `#line 1 "Original.c"` so `__FILE__` and `__LINE__` elsewhere stay
  the same. Re-emit the function's own string literals and jump tables in the asm.
- **Callers in the same file lose what clang inferred from the C body** (parameters not captured,
  return value range, memory effects), so their codegen changes. Dump the faithful build's optimised
  IR (`tools/irlab.py emit`), then restore what C can say: `__attribute__((noescape))` on pointer
  parameters, and an always-inline wrapper under the original name that states the return range
  (`if ((INTN)Status > 0) __builtin_unreachable ();`, signed, because EFI_STATUS is unsigned). Callers
  in other files are unaffected (no LTO).
- **Static helpers called only from the lifted body** disappear or move; give them a reference after
  the last line (section 3).
- **Check every struct offset and call target against the image yourself** (see the fncmp lessons in
  section 1).
- Unwinding: start from the asm, convert inner pieces back to C one at a time, and keep fncmp exact at
  each step; the transcriber for the largest lift is in `tools/asmlift/qfw/`.

## 6. Verifying a release

- Google publishes each image as `gs://gce_tcb_integrity/ovmf_x64_csm/<sha384>.fd` with an
  endorsement `<sha384>.fd.signed` (a protobuf: golden measurement plus an RSA-4096 PSS/SHA-256
  signature, signer certificate and CA bundle). The endorsement carries the build time and Google's
  internal changelist; its commit field is empty.
- `make verify` (`tools/release-verify.py`) fetches the endorsement for the SHA-384 of our image,
  verifies the chain to `GCE-cc-tcb-root` (pinned by fingerprint in `tools/trust/`, published by
  Google at pki.goog) and checks the signed digest equals ours. CI fails if it does not.
- Neighbouring releases are natural experiments: the release a week earlier shared identical code in
  74 of 117 modules, which shows how much changes between builds.
