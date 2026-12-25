# permute-fncmp

Drives [decomp-permuter](https://github.com/simonlindholm/decomp-permuter) against our x86-64 PE image
target, so its randomized C-source permutations search for a byte-exact reconstruction of one function.

## Setup (one-time; the clone + venv stay OUT of the repo)
decomp-permuter and its venv are NOT committed. Recreate them under `work/build/vendor/` (git-ignored)
at the pinned commit:
```
cd work/build/vendor
git clone https://github.com/simonlindholm/decomp-permuter
git -C decomp-permuter checkout 860b6d95b5350c2677c89b0c195c7bf3bb6bad0b   # pinned
python3 -m venv permvenv
permvenv/bin/pip install toml pycparser Levenshtein                        # workspace venv, not system
```
`permute_fncmp.py run` re-execs itself under `permvenv/bin/python3` automatically, so you invoke it with
the ordinary `python3`. Running third-party fetched code is user-approved for this task.

## How it is wired
- **base.c** = the function's TU, fully preprocessed by the pinned clang (`-E -P` + `-D__attribute__(x)=`,
  `-D__asm__(...)=`) and text-sanitized (`__builtin_*va_list`→`void*`, strip `_Static_assert`/`__restrict`/
  `__inline`). This is the **parser's view only** — perm_pycparser parses it; it is never compiled.
- **compile.sh** (`compile` subcommand) does a **body-only splice**: it takes the text between the
  permuted function's outer braces and replaces the body of the ORIGINAL function in the real TU
  (`source.c`), keeping the real signature (EFIAPI / IN-OUT / attributes) intact, then compiles single-TU
  with the captured build flags and the pinned clang in docker. A **roundtrip gate** holds: an unmutated
  splice is byte-identical to the real build.
- **FncmpScorer** (monkeypatched over decomp-permuter's `Scorer`) scores the compiled `.o`'s function
  against the IMAGE window (fncmp-resolved bounds): **0 = byte-exact** (relocated-masked compare, which
  `--stop-on-zero` halts on); otherwise `positional-divergence*10 + |own-size delta|` (register-visible
  positional diff, not difflib).
- **Behaviour oracle**: only the function body changes (splice); the source oracle (in `compile.sh`)
  rejects any change to string/char literals or `DebugPrint` argument lists (printed output); the object
  oracle (in the scorer) rejects any change to the call-anchor sequence vs our real build. The image is
  stripped, so the call-anchor baseline is OUR build, not the image.

Nothing is a fix until the behaviour oracle, **cfgdiff**, a real `make build` + **fncmp**, and a hand
faithfulness check all confirm it.

## Operator profiles
decomp-permuter's default randomizer applies ANY behaviour-preserving transform — including ones that
reach byte-exactness only by writing code no human wrote (temp-variable extraction, redundant/idempotent
stores, `volatile` barriers, type/cast randomization). Those pass the behaviour oracle but fail the hand
faithfulness check, so by default we restrict the operator weights (`settings.toml [weight_overrides]`):
- **faithful** (default): only source-natural reshuffles are enabled — `perm_reorder_stmts`,
  `perm_commutative`, `perm_reorder_decls`, `perm_reverse_cond`, `perm_struct_ref`,
  `perm_compound_assignment`, `perm_ins_block`, `perm_sameline`; every other base operator is zeroed.
  A byte improvement here is a candidate *reconstruction*.
- **`--hack`**: decomp-permuter's full defaults. Output is unfaithful-by-construction and is treated like
  a pin — labelled `(ours)`, landed ONLY at byte-exact and only with the user's call, never by default.
  Rationale: a byte-exact-but-unnatural *C* result still beats dropping to an asm body.

## Scope
Reform-fixable, **pin-free** functions (ParseCsv, ReadFile, FindBootCsv, InstallQemu). decomp-permuter's
randomizer generates source reforms (temp vars, reorderings, type/cast changes) — it does NOT generate
`__asm__` register pins, so pin-dependent fixes (e.g. CompareCsv G255's rsi/rdi pins) are out of scope.
TODO for pinned functions: `_permuter_ignore_line`-style asm preservation instead of stripping.

## Usage
```
tools/permute-fncmp/permute_fncmp.py setup   <MODULE> <FN> [--hack]   # build the work dir (out/permute/<M>.<F>)
tools/permute-fncmp/permute_fncmp.py run     <MODULE> <FN> [-j N] [--seed S] [--stop-on-zero] [--hack]
tools/permute-fncmp/permute_fncmp.py compile <MODULE> <FN> <in.c> <out.o>   # invoked by compile.sh
```
Requires `make asmdiff MOD=<MODULE>` first (for the fncmp image bounds). Needs the current build (the
roundtrip gate compares against it).

## Resource limits (required)
At `-j 4` a run nearly exhausted memory and swap on the host (2026-12-25). Run it constrained, e.g.
`systemd-run --user --scope -p MemoryMax=8G -p MemorySwapMax=0 tools/permute-fncmp/permute_fncmp.py run ... -j 1`,
and raise `-j` only with a memory cap in place.

## Results so far
- ParseCsvAndAddBootOption (2026-12-25): harness byte-faithful (an unmutated splice equals the real build); about 548 iterations at -j 1, score stayed at 30. The stock operators did not find the for-increment comma reorder, which varbeam's `mut_ivorder` did. Use varbeam for targeted reorders and decomp-permuter for broader statement/expression reshuffles.
- ReadFileToNewBuffer (2026-12-25, from lane6's MIN-swap base, ctx recaptured against the rebuilt tree): base score **313** (≈31 positional divergences + `−0x3` size). Faithful profile, `-j 1`, ~500 iterations before being stopped: best **303** — and that −10 was only a `perm_sameline` reindent of a DebugPrint line (metric noise, not a real move). Under `--hack` (30 min, 3553 iters) the score fell to **181**, but every improvement was an unfaithful artifact (temp extractions, a redundant `*BufferSize = 0;`, function-pointer temps, `volatile` barriers) — all rejected at the faithfulness gate. Neither profile reached byte-exact, consistent with ghidradiff's read that the residual is register-allocation / scheduling only, which no faithful source edit reaches.

Read: the harness, scoring and oracle are correct, but for the DIFF functions that remain the residuals are register/scheduling-level, so faithful reshuffles are unlikely to flip them. The lasting value is the tooling and the confirmation, not a landed permuter fix.
