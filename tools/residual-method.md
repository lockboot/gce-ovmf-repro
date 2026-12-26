# Residual method: dossier, review, ledger

How the last non-exact functions are worked on (lane1, adopted 2026-12-25). It replaces ad-hoc lever
trying. The principle: every gain in the last stretch came from finding a **concrete source fact the
image encodes and our source does not** (a .data vs .rodata global, a field read in place vs a cached
local, an also-measure branch, a separate 32-bit PCD). It did not come from guessing levers. So every
step starts from image evidence, and no source edit happens without a written prediction.

Source-only steering rules still apply: no compiler-flag, -mllvm or toolchain changes. Allowed levers
are listed in README-varsearch.md; each one is labelled "(ours)".

## Phases

0. **Baseline.** Rebase onto the main tip lane1 names. Then `rm -rf edk2/Build/OvmfX64 && make build &&
   make metrics`. Confirm your gate line, non-exact count and differing bytes match lane1's baseline
   before doing anything else. If they don't match, stop and report: your tree is stale or dirty.
1. **Dossier** (one function per lane, using the template below). Read-only: **no source edits**. The
   output is a file `notes/dossiers/<Module>-<Function>.md` in your own worktree. Hand lane1 its path.
2. **Review.** A second lane checks the dossier against the binaries independently. The reviewer
   re-derives the bounds and the census before reading the author's conclusions, then records agree or
   disagree for each fact. Facts the reviewer cannot reproduce are struck.
3. **Hypotheses.** Only after review. Each entry goes into the dossier's ledger and must have a
   prediction before it is built. Evidence sources, in this order:
   - **Sibling instance.** If the same function is byte-exact in another module, diff the two compile
     command lines, the preprocessed sources (`-E`) and the per-instance -D/CC_FLAGS. The residual must
     be in that diff.
   - **Upstream revision.** For stock-upstream functions, compile each upstream edk2 revision of the
     function in our tree and measure it. Google may have used a different revision.
   - **Grammar sweep.** varsearch/varbeam over declaration order, statement order, operand order,
     linkage, type width, field-in-place vs cached local, early-return vs nested. Rank by own-size Δ = 0
     first, then similarity. Keep every result, not only the best one.
4. **Report and ask.** Report to lane1 when a hypothesis moves bytes. Commit only on a function going
   byte-exact, a module flip, a behaviour reconstruction or a ~1k+ byte cascade. Otherwise continue.

## Measurement rules (errors we have already paid for)

- Bounds are **prologue-anchored**: find the function's first push/sub-rsp and its final ret/jmp. Use
  `fnbound.py --callgraph` or `clusterdrift.py` slot bracketing. Never use the fnmatch "target ~0xADDR"
  or rrdiff/funcorder windows for sizes or counts: they bleed into neighbours and sweep in a previous
  function's outlined cold block (this produced the false GetBootInfo/ParseCsv DEBUG lead).
- Count DEBUG sites with `DebugPrintEnabled`, not `DebugPrint` (tail-merging distorts DebugPrint).
- In a DIFF module, the per-function own-size Δ matters more than similarity: functions are byte-packed,
  so one size-off function displaces everything after it.
- Numbers come from a clean build of a named tip. Always state the tip.
- Wording: residuals are "subtle source/IR differences" and the open levers are named. Never write
  "regalloc", "codegen wall" or "compiler-intrinsic".

## Dossier template

```markdown
# <Module> / <Function>

Tip: <main sha> / fork <sha>    Author: laneN    Reviewer: laneM
sim <x.xxx>   own-size Δ <±0xN>   image range <0xSTART..0xEND> (how bounded)   ours range <...>
Source: <path:line-range>   Upstream status: stock / GCE-modified / reconstructed

## 1. Structural census (image | ours)
| item | image | ours |
|---|---|---|
| instruction count | | |
| frame size (sub rsp) | | |
| saved registers (push order) | | |
| stack slots used (offset: reads/writes) | | |
| direct calls (in order, by target) | | |
| indirect calls (offset, in order) | | |
| DebugPrintEnabled sites | | |
| immediates / movabs constants | | |
| global / .rodata / .data refs | | |
| conditional branches / blocks | | |
| outlined cold blocks | | |

## 2. Aligned diff
The rrdiff (or clusterdrift) aligned diff, trimmed to the differing regions, with the
register-substitution tally.

## 3. Image facts our source cannot currently produce
One line per fact. Each fact must be concrete and checkable, e.g.:
- F1: image frame is 0x68 vs 0x60: one more 8-byte slot, written at +0x.. and read at ...
- F2: image computes &Info once in the prologue (one lea) and keeps it in rbx for the whole body.
For each fact, give the evidence (addresses), and say what kinds of source construct produce it in
clang -Oz. Mark each one VERIFIED-BY-REVIEWER / DISPUTED once reviewed.

## 4. Already ruled out
Levers tried before, from notes/slop/residuals-history.md, with the measured result. Re-test any whose
measurement was taken on a stale tree.

## 5. Hypothesis ledger
| id | explains | source change | predicted effect | result (tip, Δsize, sim, module bytes) | verdict |
|---|---|---|---|---|---|
| <Fn>/H1 | F1 | ... | Δ -8, frame 0x68 | | |
```
