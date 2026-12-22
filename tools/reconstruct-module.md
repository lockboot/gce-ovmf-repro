# Reconstructing a GCE module to byte-identical: playbook & pitfalls

How to rebuild a no-source GCE module (e.g. `GooglePkg/*`) from readable C that compiles to the exact
bytes in the target image, and the non-obvious traps that cost days if you don't know them. Worked
example: `GooglePkg/Application/GSetup` (9/15 functions byte-identical; `tools/fndiff.sh`).

## The core principle

clang codegen is **deterministic**: same compiler revision + same flags + same IR → identical bytes.
We already pin the compiler (`SNAP=`) and flags (CLANGDWARF, `-Oz`, **no LTO**, DEBUG). So every byte
difference you see means **our IR differs from Google's IR**, which comes only from the C source,
headers, and INF. There is no randomness to fight — only source form to match.

## The big levers (get these right first — each was a multi-hour lesson)

1. **Make reconstructed helpers `EFIAPI` and NON-static.** This is the single most important one.
   Google's module functions are *external symbols*, not file-local statics. Consequences of getting
   it right, all at once:
   - ms_abi calling convention (args rcx/rdx/r8/r9; rsi/rdi/rbx/r12-15 callee-saved) — matches the
     target. Default edk2 CLANGDWARF is `-target x86_64-pc-linux-gnu` (SysV) with `EFIAPI=ms_abi`;
     internal statics would be SysV and never match.
   - No interprocedural specialization (IPSCCP): clang won't prove a param's range from the single
     in-TU caller and delete "dead" branches the target keeps (e.g. a `Count==0` guard).
   - Functions stay out of line (not inlined) and are emitted in **definition order**, not call-graph
     order — matching the target's `.text` layout. (Static single-TU gives inlining + BFS ordering.)
   Do NOT reach for `-fno-inline` / `-fno-function-sections` to force this — those are crutches that
   deviate from Google's flags. Use linkage instead (next point).

2. **One `.c` file per function (multi-TU), listed in `.text` order in `[Sources]`.** Isolated
   compilation reproduces the target's per-function codegen (no sibling-function influence on
   regalloc / constant pooling / attribute inference), and the link order = `[Sources]` order = the
   `.text` layout. A shared header carries includes/macros/structs/prototypes; each global lives in
   its sole user's `.c`.

3. **`gBS->CopyMem(...)`, not the BaseMemoryLib `CopyMem(...)`.** Google uses the boot service for
   memory copies.

4. **Copy a GUID by struct assignment (`dst = SomeGuid;`), not `CopyGuid(&dst, &SomeGuid)`.** With no
   LTO, `CopyGuid` can't inline, so the call doesn't match the target's inline `movq` pair. An
   *external* GUID (e.g. `gEfiCertX509Guid`) is loaded from memory; a *custom* GUID you define must be
   a **non-const extern** global, or clang const-folds it into immediate `movabs`es (the target loads
   from .rodata).

5. **Constant-hoisting of EFI error codes.** The target materializes `EFI_INVALID_PARAMETER`
   (0x8000000000000002) once and derives the rest by small adds: `+3` BUFFER_TOO_SMALL, `+7`
   OUT_OF_RESOURCES, `+0xc` NOT_FOUND. To reproduce, keep that constant live — a function-scope
   `Status = EFI_INVALID_PARAMETER` default that is NOT immediately overwritten (single-exit style),
   so clang holds it in a register and derives the others.

6. **Smaller source-form choices that change codegen:**
   - Local **declaration order** sets stack-slot assignment — reorder to match (`lea 0xNN(%rsp)`).
   - `return f() != 0;` forces a compare+setcc (blocks a tail-call); `return f();` tail-calls.
   - `x > 99` vs `x >= 100` (clang may canonicalize differently); pass `UINTN` vs `(UINT32)` casts
     exactly as the target's register width shows.
   - Print/alloc ordering and which args are constants (e.g. a `delta` that's always `sizeof(T)`
     should be written as the constant, not `new - old`).

7. **A constant/flag predicate the image CALLS (not inlines) lives in a SEPARATE library/TU.** If the
   target keeps a dead branch guarded by a function that just `return FALSE;` (e.g. a disabled-feature
   or telemetry-enabled flag), that function is in a *different object*. Because there's no LTO, clang
   compiling your `.c` sees only its extern decl, cannot constant-fold, and KEEPS the dead branch —
   matching the image. Define such predicates in their own INF/`.c` (a separate LibraryClass), declare
   them `extern` in the caller. Defining them in the same TU makes clang fold the branch away.
   (PvUefiLib: `PvUefiUsePortIoCall`, the telemetry-enabled gate, etc. → a GCE feature/telemetry lib.)

8. **Use `sizeof(T)`, not the literal, for a size the image also uses elsewhere.** clang shares the one
   constant (e.g. a request-size default that equals the `ZeroMem` length) → the `movl $0xNN,%esi;
   movl $0xNN,%edx` hoist matches. A bare literal may not get shared.

9. **Mirror the image's control structure, not just its logic.** A combined mask test
   `if (f & (A|B))` compiles branchless (`and/shr/or`, `cmov`); the image's nested
   `if (f&A){...}else{...if(f&B)...}` compiles to the `btl/jb/jae` branch chain. Likewise a 3-way null
   guard: `if (a&&b&&c)` may go branchless, nested `if`s give the per-arg `je` short-circuit the image
   uses. Match the nesting.

10. **Globals the image tests against 0 (`cmpb $0`/`cmpq $0`+`je`) are NON-static.** A `static` global
    makes clang compare against 1 (it tracks the initializer). Declaration order sets `.bss`/`.data`
    layout, so order globals to match the image's relative addresses. (Pairs with lever 1: external
    linkage defeats the value-tracking that rewrites the compare.)

## Workflow

1. **Inventory** the module's source files from its `__FILE__` strings (the image is a DEBUG build, so
   ASSERT `__FILE__`/`__LINE__` survive): `strings -e l module.efi`. Most are upstream edk2 libs that
   compile byte-identical for free; only the module's own `.c` (often ASSERT-free, so absent from the
   string list) must be reverse-engineered from the HLIL/disasm.
2. **Write** the INF (non-static EFIAPI, one `.c` per function, `[Sources]` in `.text` order) and the
   `.c` files from the Binary Ninja HLIL (`tools/hlil.py`) + disassembly.
3. **Build & measure:** `make build MODULE=.../X.inf`, `make asmdiff MOD=X` (whole-module insn counts),
   `make fnmatch MOD=X` (per-function exact/similar via the .map).
4. **Converge per function** with `tools/fndiff.sh` (masks layout operands). Target function addresses
   come from the HLIL (`tools/hlil.py funcs`); built addresses+sizes from the linker `.map`
   (`grep -iw <Fn> out/<snap>/X.map | awk 'NF==5{print $1,$3}'`). **Fix logic first** (match instruction
   count + operations), **then** chase register allocation via the levers above.

## The wall (when to stop)

After logic + the big levers match, the residue is clang **register allocation, stack-slot assignment,
and cold-block placement**. These are deterministic but only reproduce under Google's *exact* source
form (variable count/order, single- vs multi-exit, operation order), which the disassembly does not
fully pin down. Expect a long tail where functions are *logically identical* (same ops) but differ in
register choices. That is a reasonable stopping point: **the image is still `BASELINE: IDENTICAL`** —
`make baseline` fills any not-yet-exact module from the target's own sections and SHA-checks the whole
`.fd`, listing the remaining from-source work in `out/<snap>/baseline-blobs.txt`. A module stays on
that list until byte-exact; the endorsed image is reproduced either way.
