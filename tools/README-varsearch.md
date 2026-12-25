# Automated source-mutation search (varsearch.py + varbeam.py)

Hand-trying source forms one `make build` at a time is the bottleneck for the last hard-core
non-exact functions (register-seating / block-placement / ConstantHoisting tie-breaks). This pair of
tools automates it: generate **behaviour-preserving, line-neutral** source mutations of ONE function,
compile each in seconds (single-TU, no full build) via `variants.py`, score against the image, and
search combinatorially, surfacing the best variants as a diff a human vets before committing.

- **`varsearch.py`** — the OPERATOR LIBRARY (owned by lane3) + the original singles/pairs driver.
- **`varbeam.py`** — the K-wide BEAM driver (owned by lane5); `import varsearch as VS`, uses
  `VS.OPERATORS`, `VS.line_neutral`, `VS.logical_line_sites`, `VS.source_diff`.

Both build on `variants.py` (single-TU recompile + per-function byte gate + bytes/insn/imm/sim ranking)
and never touch `edk2/`. Run from the repo root after a `make build`.

## What it optimises for

`variants.py` masks relocation fields, so a variant's compiled object bytes ARE its final linked bytes
for the function. Ranking key, best first: `bytes-exact` (same bytes outside relocations — a real
hit), then `insn-exact` (same normalized instructions), `imm-exact` (differs only in immediates, i.e.
a `__LINE__`/frame-offset shift = a line-neutrality miss or a near-hit), then `sim` (difflib ratio).
**Only a bytes-exact hit is self-justifying**; everything else is a LEAD to explain against the image.

## Operator contract (what varbeam imports)

`VS.OPERATORS` is a list of pure callables:

    op(fn: str) -> iterable[(label: str, variant_text: str)]

`variant_text` is the FULL mutated function text (not a find/replace), so the beam composes freely:
`op(parent_member_text)` on every beam member each generation. `label` carries a category prefix for
provenance/weighting (see below). Operators have no I/O and no global state.

Hard constraints (lane1): every mutation is **behaviour-preserving** (only the provably-safe transforms
below) and the search keeps only **line-neutral** variants —
`VS.line_neutral(ORIGINAL_base_fn, variant)` returns True iff the variant has the same line count AND
every `ASSERT`/`DEBUG`/`__LINE__` site keeps its logical line number (tools/linelogic.py logic, honouring
`#line`). Called with the ORIGINAL committed source (not the parent beam member) so the whole mutation
chain stays neutral vs what will be committed. `--allow-line-shift` includes the line-shifting ops to
surface imm-exact leads (then place the change line-neutrally by hand).

## Operators (label prefix -> transform)

Line-neutral (default beam):
- `type.` / `ptype.` / `castparam.` — retype an int local / by-value int param / to the body's cast type
- `declswap.` — swap adjacent local declarations;  `stmtswap.` — swap adjacent independent assignments
- `moveassign.` — move a straight-line assignment down to its first use
- `cond.` — reverse/rotate the operands of an `&&`/`||` chain in an `if`
- `commute.` — swap a relational comparison's operands and flip it (`A < B` -> `B > A`): reseats the
  cmp operand order + cmov polarity (ApplyPcd's `cmpw`, FindBootCsv's loop bound, GetBootInfo)
- `dbgargs.` — permute a multi-arg DEBUG's trailing args (shapes end-of-fn live ranges; CHANGES debug
  output, vet the format) ; `rw.*` — if/else <-> early-return/goto/invert (variants.py rewrites)
- `assert.` / `eqsucc.` / `assertcollapse.`/`assertexpand.` — ASSERT_EFI_ERROR<->ASSERT(!EFI_ERROR),
  `!EFI_ERROR`<->`==EFI_SUCCESS`, if(C){ASSERT(FALSE)}<->ASSERT(!C)
- `deadinit.` — drop a dead initialiser;  `while.` — for<->while;  `uncache.` — re-inline a cached field
- `static.`/`unstatic.` — toggle STATIC on a local (emission/DCE lever)
- `regpin.` / `regpinp.` (ours) — pin a LOCAL / PARAM to a specific callee-saved register via
  `register T x __asm__("rNN")` + same-line `__asm__("":"+r"(x))` at the first def (a param goes
  through a register-copy local `p_r` appended to the first decl line, with body uses renamed). One
  variant per (var, reg) over {rbx,rbp,r12,r13,r14,r15}; the beam composes several to reproduce a
  whole-function callee-saved assignment (read targets off rrdiff's sub-map). Skips vars whose own
  address is taken (`&p->member` is allowed). Lands only on dominant long-lived values; a value the
  image moves between registers mid-function needs a scoped pin, not a whole-lifetime one.
  `VARSEARCH_PINMAP="Var=reg,Var=reg"` seeds both ops from a known image reg-map (only the mapped reg
  per var, unmapped vars skipped; any register name accepted, e.g. rdi/rsi for MS-ABI callee-saved).
  `regpinp.` ADDS a copy, so it only helps when the image itself copies the param; a param the image
  receives straight into a callee-saved reg via the prologue gets worse under it.

Line-shifting (only under `--allow-line-shift`, imm-exact leads):
- `ternary.` (LHS=C?A:B -> if/else), `split.`/`combine.` (init<->decl+assign), `cacheptr.` (cache an
  array base), `splitvar.` (second live copy of a value), `loop.cpupause`/`loop.memoryfence`.

## A hit is a LEAD, not a commit

varsearch ranks by BYTES; it does not understand semantics. A type narrowing can lower d-ins while
being wrong (truncating an address / SEV C-bit / TDX shared bit above bit 31). A `dbgargs`/`commute`
hit is the image's form only if the image truly has it. Every hit must pass a full `make build` +
all-consumer exact-set check (varsearch rebuilds one TU in isolation) before committing. The report
says so, and emits `VS.source_diff(orig, best, label)` — the diff a human applies.

## Usage

    # singles + pairs (varsearch's own driver)
    python3 -I tools/varsearch.py <Module> <Function> [--target-range START-END] [--singles-only]
    # K-wide beam over N generations (lane5's driver; background-friendly)
    python3 -I tools/varbeam.py   <Module> <Function> [--width K] [--gens N] [--allow-line-shift] ...

Pass `--target-range` (hex, from fnbound/verify-lead) whenever the auto-estimated target window does
not match the function's instruction count (a wrong window corrupts the ranking, not the byte GATE).
Run a per-function sweep as a background job; the GATE line proves the harness reproduces our build.

**TRUST A SWEEP ONLY WHEN ITS GATE SAYS `EXACT`.** The gate compiles `_orig` (the unmodified snapshot
source) and checks its function bytes equal the real build's. If it prints `DIFFERENT`, the captured
compile context is stale or unfaithful (e.g. it predates a rebase) and every d-ins/sim is meaningless
-- recapture (varbeam recaptures by default; `--no-recapture` opts out) and rerun until the gate is
EXACT before acting on any result.

**Most common GATE-FAILED cause: a STALE build object.** If you edited the function, then reverted
the edit with `git checkout` WITHOUT rebuilding, `out/.../X.efi` and the module's `.obj` still hold the
experimental code while the source is clean -- recapture snapshots that stale object, so the gate shows
the whole function "DIFFERENT" (its byte count ~= the function size). Fix: rebuild the module
(`make build MODULE=<inf>`) so the object matches the current source, THEN run the sweep. (Verified: a
reverted GetBootInfo experiment left BdsDxe's object stale -> GATE FAILED 791 bytes; a plain rebuild
made it EXACT. A sibling function untouched by the experiment gated EXACT throughout, which is how you
tell a stale-object failure from a genuine capture/flag bug.)

## Capture staleness (variants.capture will REFUSE a stale object)

The #1 cause of a spurious `GATE FAILED` is a STALE build object: a source edited + built then
reverted (`git checkout`) without a rebuild, or a library/INF change that AutoGen did not
invalidate. The GATE then compares clean source against the stale object and reports the whole
function "DIFFERENT" (~ the function size in bytes). `variants.capture` now refuses when the object
is older than its source or the linked `.efi`, printing a rebuild hint.

Before any sweep: run `make build` so the object matches current source. After ANY library/INF
change (e.g. a PvUefiLib `.inf` edit like B94/B97), also `rm -rf edk2/Build/OvmfX64` first and
clean-build -- AutoGen does NOT invalidate on INF edits, so a plain rebuild can leave stale
AutoGen.h/PCD values and the single-TU rebuild will not reproduce the module. Trust a sweep only
when the GATE prints EXACT.

## sim is single-TU disassembly text, NOT the published byte total -- VERIFY every hit (lane6, 2026-12-25)

The `sim` column is `difflib.SequenceMatcher(target_normalized_disasm, variant_normalized_disasm).ratio()`
computed on the **single-TU `v.obj` disassembly** (variants.py line ~531), NOT on the final linked
.efi and NOT on the module ndiff. Two consequences the lanes must guard against:

1. **A sim gain can be a NO-OP in the real build.** Commutative operand flips are IDENTICAL IR in
   clang -- `X == NULL` <-> `NULL == X`, `A > B` <-> `B < A` -- and link to a **byte-identical .efi**.
   Yet the sweep reports a sim GAIN for them, because the flip changes the operand ORDER in the
   disassembly *text* that SequenceMatcher scores, even though the emitted code is unchanged.
   Measured examples (tip 60467f5335): IsCert `DbxSize > 0` -> `0 < DbxSize` scored sim 0.788 ->
   0.887; Pkcs7 `CertStack == NULL` -> `NULL == CertStack` scored 0.722 -> 0.812. BOTH produced a
   SecurityStubDxe.efi whose SHA-256 is byte-identical to baseline (ndiff 23351 and TOTAL 115566
   unchanged). The .obj hash changed (debug/line info only); the .efi did not.

2. **The GATE only validates `_orig`, not each variant.** The `GATE (_orig vs our build): ... EXACT`
   line confirms the BASELINE single-TU compile matches the full build. It does NOT re-check that a
   VARIANT's single-TU compile matches that variant's full build. A variant whose standalone compile
   diverges from the integrated build (surrounding ASSERT/DEBUG/PCD context canonicalises differently)
   will carry a single-TU sim that the real build does not reflect.

**Rule: never treat a varbeam/variants hit as real on `sim` alone.** A hit counts only if a full
`make build` + `make metrics` shows the module **ndiff drop** (and, for a claimed byte-identical or
size-exact win, the linked **`.efi` SHA-256**, or the per-module `.obj` hash, actually changes toward
the target). `bytes-exact=YES` in the report is trustworthy (it is a masked-byte compare); the
`sim` float is only a ranking heuristic and must be ndiff-verified. Commutative flips are identical
IR -- never a real win; skip them.
