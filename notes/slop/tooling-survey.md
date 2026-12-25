# Tooling survey: existing IR/MIR analysis + "find the source that compiles to this binary"

Written for: lane1-coord and the lanes (technical teammates).

Task (lane1): survey existing tools that already solve LLVM IR/MIR analysis and the
"recover/steer the source that compiles to this binary" problem, instead of hand-rolling more.
Evaluate each against our constraints and finish with a ranked adoption plan.

## Our constraints (the filter every tool is judged against)

- **Compiler is pinned**: clang snapshot `clang-llvmorg-24-init-211-g4584a648-1` (LLVM 24 dev,
  211 commits past `llvmorg-24-init`, hash `4584a648`), living inside the build Docker image.
- **No `opt`/`llc` binaries ship** in that image. `clang -mllvm <flag>` *does* work (the flag is
  forwarded to the backend), so any backend diagnostic reachable through the clang driver is
  available today with zero new infrastructure.
- **Analysis-only.** Nothing a tool emits enters the build. Fixes stay **plain C source**.
- **Target is x86-64 PE/COFF** (`.efi`), DEBUG `-Oz` CLANGDWARF, no LTO, regalloc per-TU.
- **We already have** `fncmp.py`: the authoritative relocation-aware per-function byte comparator
  (EXACT / DIFF / UNRESOLVED / ABSENT). Any scorer/interestingness test can call it.

The residuals these tools would attack are all **subtle source/IR-shape differences** that survive
to the backend: block placement / const-hoist (TdxDxeEntryPoint +0x2), tail-merge thresholds
(CompareCsv, DebugPrint), branch-sort / compare-operand order (ShouldProcessHashExtendEvent),
register-pressure divergence (FindBootCsvWithinDirectory +0xa), spill choice (Pkcs7GetSigners),
and `.rodata` jump-table placement (the 4 `leaq` cases from the sweep).

---

## Per-tool evaluation

### 1. clang `-mllvm` backend diagnostics + optimization remarks  —  **runs today, no new infra**
- **What it does**: `-mllvm -print-after-all` / `-print-changed` dump IR after each pass
  (`-print-changed` only after passes that *changed* the IR). `-fsave-optimization-record` writes
  YAML remarks consumed by `opt-viewer.py` / `opt-diff.py`; the `-Rpass*` family prints
  inline/vectorize/regalloc remarks to stderr.
- **Runs with our toolchain?** **Yes, directly** — all of these are driver/`-mllvm` flags on our
  pinned clang; no `opt`/`llc` needed. Caveat: `-print-changed` output through clang can differ
  slightly from standalone `opt` (pass pipeline construction), so treat it as *our* pipeline's
  truth, which is exactly what we want.
- **Effort**: ~zero. Add a flag, diff two YAML/IR dumps (ours vs a minimally-mutated source).
- **Residuals it attacks**: diagnosis of *why* a transform fired — inline decisions, const-hoist,
  which pass first introduced a divergence. It explains; it does not itself produce asm.

### 2. cvise (preferred) / creduce  —  C source reduction with `fncmp` as interestingness
- **What it does**: shrinks a C file to a minimal fragment that still satisfies an
  "interestingness" test. We'd set interestingness = "builds **and** `fncmp` still reports this
  function DIFF" (or EXACT, to find the minimal source that flips it).
- **cvise vs creduce**: cvise is the actively-maintained parallel Python port (same `clang_delta`
  backend; last push Apr 2025; a rewrite with 9x–85x speedups was presented at the Oct 2025 LLVM
  dev meeting). creduce 2.11.0 still works but is slower and serial. **Use cvise.**
- **Runs with our toolchain?** **Yes** — it only needs a build+test script; the build is our
  Docker clang, the test is `fncmp`. Fully analysis-only (it mutates a *scratch* copy, never the
  shipped source).
- **Effort**: low–moderate. Wrap `make build` + `fncmp` verdict in one interestingness script.
  The real cost is that reduction over a full module build is slow; scope it to one TU.
- **Residuals it attacks**: isolates *which source construct* drives a divergence — the highest-
  leverage use is "reduce until the +0x2 disappears, read what changed." Direct fit to our method.

### 3. Containerized **Release+Asserts** LLVM built at commit `4584a648`  —  unlocks `opt`/`llc`/`-debug-only`
- **What it does**: a from-source build of `llvm-project` at our exact commit, configured
  `-DCMAKE_BUILD_TYPE=Release -DLLVM_ENABLE_ASSERTIONS=ON -DLLVM_TARGETS_TO_BUILD=X86`, Ninja.
  Assertions-on is what enables `-debug`/`-debug-only` output. Gives us standalone `opt` and `llc`
  plus pass traces: `-debug-only=branch-folder,machine-scheduler,regalloc,block-placement`.
- **Runs with our toolchain?** **Matches it** — same commit = same codegen as the shipped clang,
  so traces are authoritative, not approximate. Kept in a **separate analysis container**; nothing
  from it enters the build image (satisfies "install nothing into the build image").
- **Effort**: moderate–high (one-time). X86-only Release+Asserts build is far smaller/faster than a
  full Debug build but still a real compile + container. Pass/debug-type names should be confirmed
  in the source at that commit (they drift between versions).
- **Residuals it attacks**: the **scheduling / regalloc / block-placement / tail-merge** residuals
  that `-mllvm` alone can only hint at — here we get the actual decision trace. Also the enabling
  dependency for tools 4 and 5. **This is the gold-standard diagnostic; highest value for the hard
  residuals, highest setup cost.**

### 4. alive2 (translation validation)  —  vet that a candidate source mutation is semantics-preserving
- **What it does**: checks IR→IR *refinement* (not strict equality) with Z3; its clang plugin
  (`tv.so`, loaded via `-fpass-plugin` + `-Xclang -load`) validates that our optimizations preserve
  semantics. Use: confirm a source change we make to steer codegen doesn't silently change behaviour.
- **Runs with our toolchain?** **Only after tool 3** — the plugin needs an LLVM built with
  `LLVM_ENABLE_RTTI` + `LLVM_ENABLE_EH` (and Z3, re2c). Our build image lacks this; build it in the
  analysis container. **No interprocedural support** — spurious counterexamples if run across
  inlining; scope to single functions.
- **Effort**: moderate on top of tool 3 (add RTTI/EH to that build, build alive2, Z3).
- **Residuals it attacks**: none directly — it's a **safety net** for our mutations, aligned with
  the standing rule to reconstruct image behaviour exactly, including in security paths.

### 5. llvm-reduce  —  IR/MIR reduction (companion to cvise, not a replacement)
- **What it does**: reduces an IR or MIR file to a minimal fragment satisfying an interestingness
  test. Unlike cvise it operates below C, so it can isolate divergences that only appear after a
  specific pass.
- **Runs with our toolchain?** **Needs `opt`/`llc`** to turn reduced IR/MIR back into asm for the
  test — i.e. depends on tool 3. Not usable with the build image alone.
- **Effort**: low *once tool 3 exists*; it's a standalone binary in the same build.
- **Residuals it attacks**: MIR-level isolation of scheduling/regalloc divergences — complements
  cvise (C-level) with below-C granularity.

### 6. decomp-permuter  —  behaviour-preserving C permutation toward a target
- **What it does**: randomly/structurally permutes a C function (preserving behaviour) to maximize
  an asm-match score against a target `.o`. Conceptually the closest tool to our whole task.
- **Runs with our toolchain?** **Not out of the box.** Its scoring is built around MIPS/PPC/ARM32
  via an asm-differ-style scorer; **no confirmed x86-64 / clang / PE scorer**. The compile step is a
  user script (clang is fine), but scoring x86-64 PE would mean writing a scorer — and we already
  have one: `fncmp`. Adoption = wrap `fncmp` as the permuter's scorer.
- **Effort**: moderate–high (build/adapt an x86-64 PE scorer bridge to fncmp; verify permutations
  stay behaviour-preserving on our code).
- **Residuals it attacks**: in principle all of them, by search — but the search is only as good as
  the scorer and the permutation set. **Promising but speculative; lower priority than cvise**,
  which gets the isolation benefit with far less bespoke glue.

### 7. objdiff / asm-differ  —  interactive asm diffing
- **What it does**: side-by-side relocation-aware asm diff. objdiff disassembles x86-64 (iced-x86).
- **Runs with our toolchain?** **Partially.** objdiff's x86 **PE/COFF relocation** handling is
  32-bit only (`IMAGE_REL_I386_DIR32|REL32`); our target is x86-64 PE. Disassembly works; the
  relocation-aware part — the whole point — doesn't cover our format.
- **Effort**: low to try, but **marginal gain**: `fncmp` already does relocation-aware x86-64 byte
  comparison, which is what we needed objdiff for. Keep as an optional human-facing viewer only.
- **Residuals it attacks**: none we can't already see.

### 8. m2c (asm→C decompiler)  —  **not applicable**
- Supports MIPS / ARM / PowerPC / SuperH. **No x86.** Out.

### 9. llvm-mca  —  niche
- Static throughput/scheduling model for an asm snippet. Could rationalize a `machine-scheduler`
  difference, but needs tool 3's asm and is a weak signal vs the `-debug-only=machine-scheduler`
  trace. Skip unless a specific scheduling residual resists everything else.

### decomp.me scoring
- The decomp.me "match %" is just an asm-diff score behind a web UI; the useful part is the scorer,
  which is the asm-differ/objdiff lineage already covered under 6–7. Nothing to adopt separately;
  our `fncmp` verdict is a stricter score.

---

## Ranked adoption plan

1. **clang `-mllvm -print-changed` + `-fsave-optimization-record`/opt-viewer** — adopt now, zero
   new infra. First reach for *every* residual: see which pass diverged before doing anything else.
2. **cvise + `fncmp` interestingness** — low effort, high leverage. Minimal-source isolation of a
   divergence; directly serves the "which C construct causes this" question. Wrap `make build` +
   `fncmp` in one script.
3. **Containerized Release+Asserts LLVM at `4584a648`** (X86-only, Ninja) — one-time moderate build,
   analysis container only. Unlocks `opt`/`llc` + `-debug-only` pass traces — the authoritative
   diagnostic for the scheduling/regalloc/block-placement/tail-merge residuals, and the dependency
   for 4 and 5.
4. **llvm-reduce** (on #3) — MIR/IR reduction, below-C companion to cvise. Cheap once #3 exists.
5. **alive2** (on #3, +RTTI/EH/Z3) — semantics-preserving safety net for our source mutations.
6. **decomp-permuter with an fncmp scorer** — only if 1–3 leave a residual unexplained; needs a
   bespoke x86-64/PE scorer bridge. Speculative.
7. **objdiff/asm-differ, llvm-mca, m2c** — skip (marginal / not applicable). objdiff optionally as a
   human viewer; m2c has no x86.

**Net recommendation**: items 1 and 2 pay off immediately with no build-image changes. Item 3 is
the one real investment and the unlock for the hardest residuals — **install nothing into the build
image; stand #3 up as a separate analysis container, and confirm the `-debug-only` pass-type names
against the source at `4584a648` before relying on them.** Everything above is analysis-only; fixes
still land as plain C.

## Sources
- decomp-permuter — https://github.com/simonlindholm/decomp-permuter
- objdiff — https://github.com/encounter/objdiff
- m2c — https://github.com/matt-kempster/m2c (MIPS/ARM/PPC/SH; no x86)
- alive2 — https://github.com/AliveToolkit/alive2 ; Regehr intro https://blog.regehr.org/archives/1722
- cvise — https://github.com/marxin/cvise ; creduce — https://github.com/csmith-project/creduce
- LLVM build/assertions — https://llvm.org/docs/GettingStarted.html ; https://www.llvm.org/docs/CMake.html
- optimization remarks / opt-viewer — https://llvm.org/docs/Remarks.html
