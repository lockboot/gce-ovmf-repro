# tools/

Scripts for reproducing GCE's OVMF byte for byte. There are many; this page lists the ones worth
reaching for first, grouped by the job, with the specialised or historical ones at the end.
Run everything from the repository root. Most module arguments accept `Name` or, for the
duplicated CPU modules, `Name@GUID8` (the first 8 hex digits of the FILE_GUID).

## The source of truth for size / exactness: `fncmp.py`

**Every own-size or exactness claim about a function must be confirmed with `tools/fncmp.py MODULE FN
[snap]`.** It is the one authoritative per-function comparator; the other size/similarity tools below
(`clusterdrift`, `rrdiff`, `funcmatch`/`.fn` sim, `varbeam` sim) are HEURISTICS for ranking and
hunting and have each produced a wrong answer (chained false +0x0, false-EXACT twin pairing, window
bleed, single-TU disasm-text sim). Treat their numbers as leads, not facts, and confirm with fncmp.

| Tool | What it does |
|---|---|
| `blockers.py <MODULE|all> [snap]` | **What stands between a DIFF module and IDENTICAL.** Lists every byte-level blocker by class: non-exact functions (fncmp), order movers (LCS, with funcmatch placement for tiny functions fncmp leaves UNRESOLVED), displacement bytes explained by an earlier size or order offset (computed and subtracted), and any remaining section bytes (.data split into relocated pointers vs content via .reloc; headers; gaps), each with offset and symbol. Raw-byte closure (lane1): the verdict says IDENTICAL only when the module's RAW bytes equal the image's; data that sits at a different address under byte-exact in-place functions (fncmp resolves the reference to the right global, so the function is EXACT) is listed as a data-layout blocker, moves explained by a code shift are counted as displacement, and an account that does not close prints "NOT IDENTICAL: N raw bytes unaccounted". Ends with a one-line verdict "IDENTICAL once: ...". Use it as the work queue for each module. Needs `make asmdiff MOD=...`. (lane4) |
| `asmlift/qfw/` | The transcriber that produced the InstallQemuFwCfgTables inline-asm sibling (G268): map symbol resolver, image-to-asm transcription with symbolic call/data targets, jump tables and strings re-emitted, and the splice into a copy of the C file. Function-specific (hard-coded addresses and lines); kept as the record of the lift and the starting point for unwrapping it back into C. See its README. (lane3) |
| `fncmp.py MODULE FN [snap]` | **Authoritative per-function comparator.** Built bounds from the linker map; image bounds ONLY from independently resolved anchors (unique masked-prologue match, or a prologue-confirmed call-target anchor when the prologue is ambiguous) with both neighbours resolved and the image end taken from the next function's OWN prologue — never chained; prints UNRESOLVED and refuses a delta if it cannot bound the function independently. Identity gate (called-ness + caller confirmation) so a same-shape twin cannot pass (reports ABSENT on a called-ness mismatch). Verdict compares RAW BYTES, normalising only the rip-disp32 / rel32 fields by resolving their targets (same callee identity for code, same bytes for data); reports own-size delta, first divergent instruction pair, and the per-instruction diff. Run `make asmdiff MOD=<MODULE>` first. Identity hardening (lane1): a call/jmp out of the function is checked for callee identity even when its bytes or target address match (the image can hold a different function at the same address); masked prologue matches also verify the masked call targets (no same-shape lookalikes); a data reference into a sized global must move by that global's majority delta (catches a wrong field in zero-filled .bss). Regression suite: `fncmp_test.py` (must pass before relying on fncmp; includes two synthetic planted-defect fixtures). (lane4; reviewed by lane6.) |
| `fncmp_sweep.py` | Runs fncmp over every function in the DIFF modules and tallies EXACT / DIFF / UNRESOLVED / ABSENT; the strict re-check of masked-exact claims (2026-12-25: 1259 functions, 0 genuine failures; 22 UNRESOLVED blind spots, 4 jump-table-base lea cases from a 2-byte padding difference). (lane4) |

## Start here: the everyday loop

| Tool | What it does |
|---|---|
| `make baseline` / `make compare` | Build, check the exact-hash baseline, and classify every module IDENTICAL / REBASED / DIFF (`compare.py`). REBASED means identical once relocated to the image's XIP address; the annotation shows the firmware-volume placement delta. |
| `make metrics` (`metrics.py`) | Per DIFF module: differing bytes, non-exact functions, **in place** (exact and at the target's .text offset), **order** agreement (LCS) with the first movers and their library/object, and the **first divergence** per PE section with the map symbol it falls in. History in `notes/metrics.csv`. Non-exact and in-place are the progress measures; differing bytes are noisy (any size change shifts every later address). Layout columns by lane2. |
| `fddiff.py <target.fd> <built.fd> [--headline]` | FD-level diff of the from-source OVMF.fd vs the target, mapped to FV / FFS / section / module and classed DIFF / REBASED / CONTAINER. Headline: differing bytes and files plus the hash verdict. Works on decompressed FFS (raw .fd bytes are mostly LZMA noise). REBASED = byte-reproduced, only the GenFv load address differs; converges once earlier modules are exact. Runs at the end of `make metrics` (lane6). |
| `make progress` (`progress.py`) | Regenerates the README progress bars from the compare output and `notes/module-status.txt`. |
| `make fnmatch MOD=...` (`funcmatch.py`) | Per-function exact / similarity list for one module. Counts only code input sections. **Masks call targets and rip displacements**, so "exact" means the instruction stream matches, not that it calls the same callee (see `calltargets.py`). *Heuristic: its sizes/exactness are a ranking signal — confirm with `fncmp.py`.* |
| `verify-lead.py <Mod> <fn>` | One-command check of a single function: correct bounds, verdict (PRESENT-AND-EXACT, LAYOUT-ONLY, REGALLOC, CODE-DIFF, MIS-PAIRED). Re-run `make fnmatch` first so it isn't stale. |

## Find the real function in the stripped image

The image has no symbols, and similarity-based pairing mis-places small or restructured functions.

| Tool | What it does |
|---|---|
| `fnbound.py MOD=... [--callgraph <fn>]` | Splits the target's .text into real functions. `--callgraph` locates one function by call targets, exact-function anchors and its callers: the most reliable locator. |
| `rrdiff.py MOD FN` | Reverse-rename anchored per-function diff: anchors the built body in the target by best sliding window (more reliable than funcmatch's window), prints the aligned diff and tallies register-substitution pairs, so a consistent callee-saved permutation stands out from real operand differences. The method behind G170/G168 (lane4). *Heuristic (sim + aligned diff), not a size/byte authority — confirm own-size and exactness with `fncmp.py`.* |
| `gen-symorder.py <module.map> <out> --section .text\|.data\|.bss --order a,b,... [--tag T]` | Generates an lld --symbol-ordering-file from a module's own .map: every symbol of that section in its current link order, with only the listed contiguous run reordered as given (refuses a non-contiguous list). Used for G177 (PvUefiRuntimeDxe .bss); works for .text too (lane4, generalised by lane3). |
| `check-override-table.py [WorkspaceCommon.py]` | Fails if a module BaseName has two blocks in the BaseTools library-order override table (a second block silently shadows the first). Run by merge-lane.sh after the cherry-pick (lane4). |
| `liveness.py MOD FN` | Per-call-site liveness diff of our build vs the target: CFG backward liveness over the EFIAPI callee-saved set {rbx,rbp,rsi,rdi,r12-r15}; for each call it prints which callee-saved regs hold a value live ACROSS the call in each build and flags the difference (OURS-EXTRA / IMAGE-EXTRA), plus the prologue save-set and frame size. For OUR flagged regs it maps the def and use-after-call to source `file:line` via `objdump -dl` on the linked `.dll` (the .efi is debug-stripped; the .dll carries final-RVA line info). For "the image keeps N more/fewer values live across calls" functions — e.g. EmulateFallbackShim (we save rsi/rdi/rbp extra), IsCertHashFoundInDbx (image keeps HashAlg in rdi across CompareGuid) (lane2). |
| `fnlint.py` | Flags mis-paired target/built functions. |
| `copyresolve.py` / `extract-module-guid.py` | Resolve and extract the right copy of a duplicated module (CpuMpPei, CpuDxe) by FILE_GUID. Never use `$OUT/<Name>.map` for those: it is one copy's map only. |
| `hlil.py` | Navigate a Binary Ninja HLIL export (`work/hlil-export/`). HLIL drops some calls and names base+offset accesses as globals; check the disassembly. |

## Diagnose why a function is not exact

| Tool | What it does |
|---|---|
| `variants.py` | Compiles C variants of one function exactly as the build does and ranks them against the image. The authoritative per-function gate (`d-ins 0` = byte-exact). |
| `varsearch.py` | Operator library for the source-mutation search: ~22 composable mutations (commute, stmtswap, debugargs, ternary, declorder, condorder, eqsucc, loopform, cachedptr, earlyreturn, ...), each flagged safe/unsafe, plus the line_neutral() filter (every ASSERT/DEBUG/__LINE__ keeps its logical line). Details in tools/README-varsearch.md (lane3). |
| `varbeam.py MOD FN` | Beam-search driver over varsearch's operators: K-wide beam, N generations, parallel compiles through variants.py, line-neutral and safe-only by default (`--unsafe` results are tagged leads, never fixes); emits the best variant with rrdiff and a source diff for a lane to vet (lane5). *Its `sim` is single-TU disasm text and can report phantom gains on byte-identical (commutative) edits — never a size/byte authority; confirm every candidate with `fncmp.py`.* |
| `irlab.py` | **IR lab** — separates "which IR produces the image's bytes" from "which source produces that IR", so a lane can hand-edit the optimised IR to find the minimal change that yields a target's bytes, then map it back to source. **Candidate-finder only: every final claim is confirmed by a real `make build` + `fncmp` anyway** — irlab points at the lever, the build proves it. Analysis only (build/flags/toolchain unchanged; fixes stay plain source edits). Keyed `<Module> <Function>` (recovers the exact per-TU flags + reference object via `variants.py` capture). `emit` writes the TU's optimised `.ll` (`clang -Oz -S -emit-llvm`); `cc <X.ll>` codegens it and masked-compares the function to the real object. **Two cc methods, chosen per-function by the fidelity gate:** `disable` (`-Xclang -disable-llvm-passes`, codegen straight off the emit output) and `reopt` (re-run `-Oz` on the `.ll`). Neither is universally faithful: the serialised `-S -emit-llvm` point is not always the IR the one-shot `clang -Oz -c` hands its backend — for some functions a direct codegen (`disable`) schedules a handful of instructions differently (e.g. InstallQemuFwCfgTables: same 8457B, ~8 reordered insns / 34 byte-value deltas), and re-opt closes that gap (RAW-exact); for others (`disable` faithful: ReadFileToNewBuffer, FallbackEmulationLib 11/11, TdxDxe) re-opt would perturb instead. **Which mode for which experiment:** a codegen-only edit (register/schedule/branch-layout nudges, hand-edited MIR-ish IR) uses plain `cc` (the gate's faithful method, usually `disable`); a MIDDLE-END edit whose effect needs the optimiser to re-run — e.g. `branch_weights`/`!prof` metadata, which codegen-only ignores — needs **`cc --mid`** (alias `--reopt`), which forces the `-Oz` middle end but is GATED on `reopt` being RAW-faithful for that function (it aborts otherwise, since an unfaithful reopt would make the weight experiment untrustworthy). `roundtrip` picks and caches the RAW-identical method (`<ctx>/method.txt`); **`cc` and `cc --vs-image` are HARD-gated — they refuse ("FIDELITY GATE FAILED") unless some method reproduces the real build byte-for-byte for that function**, so an edited `.ll` is never codegen'd on an untrustworthy substrate. `--vs-image` compares the codegen'd function against the image, with image bounds taken from `fncmp` (prologue-resolved, authoritative; capture's estimated `target_range` only as fallback); own-size Δ and BYTES are authoritative, while sim/ndiff are normalised-text (difflib) hints inflated by frame-size cascades. `name <X.ll>` renames every unnamed numbered SSA value + block label in the function to a named identifier (and gives the entry block an explicit label), so a lane can reorder phi incomings / instruction lines freely — LLVM's "unnamed values must appear in ascending numeric order" rule only binds *unnamed* values; it verifies the rename is codegen-byte-neutral by default (same fidelity gate as `cc`). `mir <X.ll> --after=<pass>` dumps per-function MIR after a codegen pass (`branch-folder`, `block-placement`, `greedy`, `stack-coloring`, or `all`; `irlab passes` lists the checked names). More rigorous than `irspike.sh` (adds the byte-exact round-trip gate and the editable emit/cc split); uses the pinned clang (llc/opt are not in the toolchain). `--recapture` after a rebuild to refresh stale context. |
| `cfgdiff.py MODULE FN [snap]` | **CFG reachability diff (image vs ours), read-only** — the structural behaviour check the per-exit audits miss. They compare return values and side effects but not "which calls are reachable AFTER which"; this does. It takes fncmp's authoritative bounds, builds a basic-block CFG for each side, and ANCHORS observable events: direct calls (`call:<callee>`, resolved via the map on the built side and fncmp's independent image-start resolution on the image side), indirect calls (`icall:*0x..(%rax)`, a vtable/protocol slot), and C-string/DEBUG-format refs (`str:"…"` — needed because a DEBUG site lea's its format in a setup block that jmps to a shared print stub, so the call alone is not identifiable). Call anchors carry the block's immediate operands (`[imm:…]`) to tell apart same-callee sites such as different TdCall leaves (suppressed for the DEBUG family, which the string identifies). For every anchor it computes the set of anchored events reachable after it, then diffs the built vs image relations. Reports, in a **high-confidence** tier (both endpoints unique in each build, so the relation is unambiguous), the events reachable-after in one build but not the other; a lower-confidence tier for pairs touching a repeated label; and the anchors present in only one build. STRUCTURAL, not byte/semantic: a hit is a candidate behaviour difference to confirm by reading the source; clean is evidence (not proof) the reachable-call structure agrees. Validated on TdxDxeEntryPoint (flags the image returning after "Reduced VE support enabled" while ours falls through to the topology-enum TDCALLs); also found PvUefiPkcs7GetSigners' image NULL&&NULL path skipping `FreeSharedPages(P7Shared)` + `PERF_END` that ours runs. Requires `make asmdiff MOD=<MODULE>` first (same artifacts as fncmp). |
| `ghidradiff.sh MODULE FN [snap]` (+ `ghidra/DecompDump.java`, `ghidra/ghnorm.py`) | Decompiles the function on BOTH sides (image and our build) with Ghidra 12.2 headless (`work/ghidra_12.2_PUBLIC`, OpenJDK 25) using identical analysis, normalises auto-generated names and addresses, and diffs the pseudo-C. Registers become variables, so a pure register or scheduling difference prints IDENTICAL, while a source or behaviour difference shows the exact line. Validated both ways on TdxDxeEntryPoint: pre-G260 it shows `ZeroMem(&SysReturnData)` vs `ZeroMem(ReturnData)`; at G260 IDENTICAL. Use it before treating any residual as register-only. (lane5) |
| `passdiff.sh MODULE FN VAR_A [VAR_B]` | **Pass-by-pass IR/MIR diff between two source variants** — shows the FIRST LLVM pass at which the target function's IR diverges, so you can tell whether a residual is born in the source/early-IR or in a specific optimisation/codegen pass. Compiles each variant single-TU with the pinned clang and the captured per-TU flags, `-mllvm -print-after-all -mllvm -filter-print-funcs=FN` (covers both the new-PM IR passes and the MIR codegen passes — register-alloc / scheduling live in the MIR half), normalises away debug-info node renumbering, and reports the first diverging pass + a diff. `--changed` uses the lighter `-print-changed=diff` (middle-end IR only); `--list` dumps the pass headers. VAR_B defaults to the captured baseline source.c. Sharpest on line-neutral / same-instruction-count variants (SSA numbers align); a variant that adds/removes instructions shows noisier but still-correct diffs. Validated on ParseCsvAndAddBootOption: the latch-reorder variant's induction phis are swapped from the very first IR dump, so that residual is a source-loop-form difference, not a mid-pipeline pass artifact. |
| `cvise-fncmp.sh` | **cvise interestingness test** for an fncmp-guided, line-neutral, behaviour-preserving mutation search of ONE function toward the image. A candidate is "interesting" (cvise keeps it) iff: only the target function's BODY changed; required behaviour tokens remain; it compiles single-TU (pinned clang, captured flags — NOT `make build`, so it is fast enough for cvise's inner loop and stateless/parallel-safe); its call/string ANCHOR SEQUENCE equals the baseline's (same callees in the same order — the single-TU stand-in for cfgdiff reachability; confirm a winner with full cfgdiff); and it is no worse than the thresholds vs the image (own-size \|delta\| and divergent-count). Image bounds come from fncmp (authoritative; the capture's target_range is only an estimate), resolved once and baked into the env for the inner loop. `--selftest` prints the baseline numbers + the `CVF_*` to export; `--verdict FILE` explains a candidate's verdict. Driver env: `CVF_MODULE/CVF_FN/CVF_BASELINE` (required), `CVF_TOKENS`, `CVF_MAX_DSIZE`, `CVF_MAX_DIV`, `CVF_IMG_START/CVF_IMG_LEN`. Needs the `cvise` package to drive the search. |
| `formscan.py` | Scans non-exact functions for ASSERT_EFI_ERROR vs ASSERT form, `== EFI_SUCCESS` vs `EFI_ERROR` polarity, and permuted parameter order. |
| `convscan.py` | Infers each callee's calling convention from how the image's call sites treat it (what survives the call, shadow space). A mismatch between image and source was the cause of many "register-only" differences. |
| `calltargets.py` | Finds exact functions whose calls resolve to a different callee in the image. Cross-check any hit against an IDENTICAL module before acting (pairing can be fooled by duplicate bodies). |
| `irspike.sh` | Dumps optimised IR, pre-register-allocation MIR and disassembly for one function with the module's own flags. Useful when the frame size or stack objects differ. |
| `shapediff.py` / `shaperank.py` / `shapeset.py` | Register- and offset-masked diffs of one function. |
| `gapaudit.py` | Does the target contain instructions we have no source for? |
| `builderr.sh <log>` | Shows the real compiler error behind a quiet build failure. |

## Line numbers and AutoGen

| Tool | What it does |
|---|---|
| `linemap.py MOD=...` | Every embedded `__LINE__`, target vs built, with the first divergence per function. |
| `assertlines.py` | ASSERT call sites (file, line, expression) in a module; diff two modules. |
| `linelogic.py FILE...` | Each line's logical `__LINE__` honouring `#line` directives; lists every ASSERT/DEBUG as physical vs image line and flags mismatches. Fast line-neutrality pre-check before a byte-compare build (lane2). |
| `strdiff.py <fd> <outdir> [--all \| MOD...]` | Per DIFF module, the strings (ASCII and UTF-16 merged pools) present on only one side, target vs build, and near-pairs (edit distance <= 2). LLD content-sorts merged strings, so one stray space or missing `\n` moves the whole pool (LegacyBiosDxe G161). No normalization; 1-2 s for all modules (lane2). |
| `autogenshift.py` / `autogensolve.py` | AutoGen.c line shift per module (reads the fresh AutoGen.c; fails loudly if stale), and a cross-module solve. |
| `ctorlist.py` | Decodes a module's ProcessLibraryConstructorList call sequence (constructor order). Prefer it over `ctororder.py`, which mis-decodes some image cases. |
| `fileversion.py` | Which upstream revision of a source file the target was built from, by its ASSERT lines. |

Levers that these feed: image-proven `(placeholder, ours)` lines, labelled `#line` directive pairs,
and the per-module AutoGen blank-line trim table in BaseTools (`ModuleAutoGen.py`).

## Function order, link order and data layout

| Tool | What it does |
|---|---|
| `targetorder.py` | Reconstructs the target's .text function order from the exact functions and reports order agreement and movers by library/object. Excludes functions under 5 instructions and data, so 100% does not guarantee a flip. |
| `gapwalk.py` | Compares the gaps between consecutive placeable functions (tiny stubs, padding, our symbols per gap, including size-0 NASM symbols). Finds misplaced tiny functions and duplicate or missing ones. |
| `relink.py` | Re-runs only one module's final link with a controlled input list (`--front`, `--lst`, `--ldreplace`), to a sandbox. |
| `genorder.py` | Real library link order from each module's genmake output. |

Levers: the per-module override table in BaseTools (`WorkspaceCommon.py`, B-rows in PATCHES),
INF `[Sources]` order, and definition position within a .c (LLVM orders functions by first reference
in the translation unit).

## Lane and integrator workflow

| Tool | What it does |
|---|---|
| `merge-lane.sh <sha>...` | Integrator merge onto goog-repro with the charter's pre-checks, baseline, compare and no-loss check. Only record PATCHES rows after it prints `MERGED (no loss)`. |
| `resync-lane.sh <laneDir> <branch>` | Resets a lane to the live goog-repro tip, copies tools and Makefile from main, regenerates Conf, builds clean, and prints MATCH/MISMATCH against main. |
| `new-lane.sh <name>` | Creates a lane workspace from local disk. |

## Firmware image utilities

`fdlayout.py` (FV and FFS layout), `fvscan.py` (modules and build paths), `ffscompare.py` (file-by-file
FFS comparison), `fvreassemble.py` (rebuild an FV from the target's own FFS files), `extract-modules.py`
| `endorsement.py FILE.signed...` | Decodes a GCE firmware endorsement (`<sha384>.fd.signed` in the bucket): build time, Google internal CL, firmware SHA-384, SNP/TDX measurement sets. The commit field is empty in every published image. |
| `release-verify.py IMAGE [--fetch] [--verify-signature --root-cert tools/trust/GCE-cc-tcb-root_1.crt] [--require-reproduced]` | Measures a .fd (SHA-256, SHA-384), fetches Google's `<sha384>.fd.signed` and, with `--verify-signature`, checks the RSA-4096 endorsement signature, the signer chain to the pinned GCE-cc-tcb-root (public cert from pki.goog, committed under tools/trust/) and that the endorsed digest equals ours. reproduced = digest match AND signature verified; exit 3 with `--require-reproduced` otherwise. Needs the `cryptography` package (lane6; notes/release-procedure.md). |
| `reldiff.py <A.fd> <B.fd> <workdir> [--all \| MOD...]` | Classifies what changed between two Google release images per module: ASSERT `__LINE__` shifts, string changes (the per-build `/build/work/<hex>/` path normalized out), code changes, or layout/rebase only. Target vs the week-older ccbdef3b: 18 code changes (network stack, DxeCore, Tcg2Dxe...), 24 identical apart from the build path, no PvUefiLib changes (lane2; notes in work/lane2/notes/release-diff-ccbdef3b.md). |
| `archmatrix.py` / `fnarch.py` | Release archaeology: per module (archmatrix) and per named function (fnarch), compare every published Google release against the target and against our build, giving the CL boundary where a function took its target form. The image versions just before and after a boundary bracket one Google source change (lane6; notes in work/lane6/notes/release-archaeology.md). |
/ `extract-guid.py` / `extract-blobs.py` (pull modules out of the .fd), `hashcheck.py`,
`baseline-build.py` / `baseline-override.py` (the exact-hash baseline mechanism), `pcddb.py` /
`pcdslots.py` / `pcdusers.py` (dynamic PCD databases and users).

`anchormap.py MOD:FN [MOD:FN ...]` (lane6): classifies each non-exact function from liveness.py +
rrdiff.py: ANCHOR (one ours->image register pair covers >=50% of the differing calls: try a single
operand/pin lever), DIFFUSE (spread over many pairs), STRUCT? (instruction count or callee-saved set size
differs: look for a missing/extra statement first).

`itemmap.py OUR.map OUR.s TGT.s [LOW] [HIGH]` (lane5): ordered .rodata/.data item map, target vs built.
Target positions come from pairing rip-relative data references in order of appearance (valid when the code
is near byte-exact); prints both ordered lists and the step where items move, appear or disappear.

`rodata_order.py OUR.map OUR.efi TGT.efi [NAME=0xADDR ...]` (lane5): derives the target .rodata symbol
order by unique value match (zero or ambiguous items via NAME=0xADDR overrides), to feed an ordering file.

`clusterdrift.py <snap> [MODULE] [fn,fn,...]` (lane2/lane3): *Heuristic — its NET over a bracketed run is a useful lead but its per-row attribution and its CHAINED image starts have given wrong answers (false +0x0 by chaining, cluster delta dumped on the wrong trailing stub); confirm any own-size claim with `fncmp.py`.* Per-function size delta for a run of
functions, built slot vs image slot (slot = next start - this start), image starts resolved by a
region-constrained prologue search, changed prologues chained from the previous start. The standard
measure for size-driven displacement: a function off by N bytes shifts everything after it. Needs
`make asmdiff MOD=<module>` first. `<snap>` is the bare snapshot name (not `out/...`). Pass the
functions in .text (map) order, starting and ending with an exact function, and check that the run ends on
a resolved (`Y`) anchor: a delta computed from a chained (`c`) neighbour is circular and reads +0x0.
Prefer it over rrdiff/funcorder windows, which bleed into neighbours.

`residual-method.md` (lane1): the working method for the last non-exact functions. It covers the baseline
check, a read-only evidence dossier per function (template inside), independent review, and a hypothesis
ledger in which every edit carries a written prediction.

## Specialised or historical

`funcorder.py` and `liborder.py` / `liborder-search.py` / `libsearch.py` (earlier library-order
experiments; `liborder.py` does not reproduce BaseTools' order exactly, so build and compare instead),
`fnbyname.py` (mis-bounds some targets; prefer `fnbound.py`), `fndiff.sh`, `dupfnmatch.sh` (superseded by
`copyresolve.py`), `clang-sweep.sh` (build one module with several compilers), `module-matrix.sh`,
`fwcfg-iter.sh` (QemuFwCfgAcpiPlatform iteration).

Notes: `fntools.md` (function-tool reference), `reconstruct-module.md` (method for a module from
scratch), `gsetup-recon.md`, `pvuefi-recon.md`.
