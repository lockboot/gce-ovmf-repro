---
name: override-table-order-workflow
description: "how to fix a module's library/function .text ORDER via the per-module override table in BaseTools WorkspaceCommon.py; targetorder for archive movers, gapwalk for tiny-stub/padding gaps targetorder filters out"
metadata:
  type: project
  modified: 2026-12-24T22:05:51.693Z
---

B70 (lane4, PvUefiRuntimeDxe): after the G174 source emission-order reorder, targetorder reported the
.text FUNCTION order 99% (104/105) with exactly ONE object out of place -- UefiLib.obj -- image links it
right after UefiRuntimeServicesTableLib, ours after BasePciCf8Lib. Op `("UefiLib","BasePciExpressLib",
"before")` in the module's _b16 -> order agreement 105/105 = 100%. WORKFLOW THAT NAILED IT: run
`tools/targetorder.py <tgt.s> <built.s> <map>` -- it prints LCS order-agreement %, the out-of-place
functions with their lib(obj) origin, AND a TARGET-vs-OURS object-run comparison; the one differing run
is the op to add. CAUTION learned: emission-order (source linkage+def-order, G174) and link-order
(objects, this table) are SEPARATE levers -- fix the source order FIRST (targetorder's "source-level"
movers), then the table handles "archive/member" movers.
BUT 100% function order + 143/144 fns exact + identical strings still left 12467 differing bytes:
a DISPLACEMENT CASCADE. The string pool sat 9 bytes later in the image because the AutoGen glue
(ProcessModuleEntryPointList/ProcessModuleUnloadList) is ~9 bytes bigger there, so every rip-relative
string/data reference had a wrong displacement. LESSON: once order is 100%, a residual byte-diff that
spans the whole .text is almost always a small code/.rodata SIZE difference early that shifts a later
pool (strings) -- find it by aligning the two .text images for the insertion offset (shift where
image=ours+N), not by chasing the thousands of displacement bytes. Here it localised to AutoGen glue =
a build/INF-config difference (entry-point/unload/ctor list), not a source function.

Reproducing the image's .text LAYOUT for a function-exact (or near-exact) module. The per-module
override table lives in edk2/BaseTools/Source/Python/Workspace/WorkspaceCommon.py as a chain of
`elif Module.BaseName == "<Mod>":` blocks, each setting `_b16` to a list of ops
`(lib, anchor)` or `(lib, anchor, "before")`. Each op pops `lib` from SortedLibraryList and inserts
it immediately after (or before) `anchor`, applied left-to-right. B-rows B1/B16-B26 etc. CRLF file:
EDIT WITH THE Edit TOOL, then verify `d.count(b'\n')-d.count(b'\r\n') == 0` (no LF corruption).

WORKFLOW:
1. `make fnmatch MOD=<Mod>` writes out/clang*/diff/<Mod>.{tgt,built}.s and copies <Mod>.map.
2. `tools/targetorder.py <tgt.s> <built.s> <map>` -> LCS order agreement % + out-of-place functions
   classified by origin lib. Whole-archive movers (a whole .lib shifted) are override-table-fixable.
   Read the TARGET vs OURS run lists; find the stable libs bracketing the moved cluster; write ops
   that rebuild the image's sequence. targetorder FILTERS tiny (<5-insn) functions, so it MISSES
   stub placement -- a module can read ~99% in targetorder yet still differ by thousands of bytes.
3. `tools/gapwalk.py <Mod>` -> for each gap between aligned functions, the image's stub kinds +
   int3/nop padding vs ours, with our map-syms. This catches the tiny stubs (FilterLibNull's
   FilterBefore*=mov al,1;ret / FilterAfter*=ret, SEV status stubs, etc.) and data/padding gaps.
   The module .text size can already match (delta +0) yet bytes differ because content is shuffled.

RECURRING IMAGE PATTERN: FilterLibNull (RegisterFilterLibNull, 6 no-ctor stubs) is linked FIRST in
.text in several modules (TdTcg2Dxe B29 lane3; PvUefiPei B40 ours: op
`("FilterLibNull","PeiMemEncryptSevLib","before")` as the LAST op so the anchor is already at the
head). Moving stubs to the front realigns everything after them (PvUefiPei 17815->6346 bytes).

G117 SAFETY: whenever a MOVED library has a CONSTRUCTOR, moving it also moves it in
ProcessLibraryConstructorList -- verify that function stays byte-exact (check <Mod>.fn for
`EXACT ProcessLibraryConstructorList`). Constructor-less libs are always ctor-safe. See
[[ctor-order-wall-vs-autogen-shift]], [[text-order-is-object-level]], [[sev-cluster-liborder-wall]].

SESSION B-rows (lane4): B30 Tcg2Dxe (93.5->99.6%), B31 Tcg2Pei (89.7->99.1%), B40 PvUefiPei
(FilterLibNull-first). What override-table order CANNOT fix: source order WITHIN one .obj (e.g.
PvUefiLib's TdxEnabled/GoneVirtual/IsConfidential defined in a different order than the image) --
that's a source reorder in the .c, not a link-order op.

MERGE COORDINATION: all lanes append elif blocks in the same region, so commits conflict on
cherry-pick if based on a stale tip. ALWAYS base your commit on the merged tip that already has the
other lanes' blocks (re-sync first), and keep your new block clear of theirs. A commit based on a
pre-merge tip gets DROPPED by resync's rebase (hit this with B30 and B31).

GOTCHA (B72, 2026-12-25): before adding a new `elif Module.BaseName=="X"` block to WorkspaceCommon.py,
grep the WHOLE elif chain for an existing X block FIRST (`grep -n 'BaseName == "X"'`) -- a terminal
`head`/truncated grep can hide a block lower down. A DUPLICATE elif shadows the real one (first match
wins in if/elif), silently dropping all its ops. Symptom: adding "one op" cascades the order badly
(e.g. PvUefiRuntimeDxe 100%->95%, TdxLib jumps to front) because the real block's B34/B80/B70 ops were
lost. Fix: add your op to the EXISTING block, don't create a second. PvUefiRuntimeDxe already had a
block (B34 DxeCcProbe, B80 TdxLib/FilterLibNull head, B70 UefiLib) -- B72 appended
`("PvUefiTdxProbeLib","BasePerformanceLibNull")` (insert AFTER) to it.

B72 OUTCOME: the PvUefiTdxEnabled "non-caching runtime instance" hypothesis (lane1) was WRONG -- the
body caches and MATCHES the image (fnbyname mis-paired it to IsTdxGuest @0x1234, an identically-shaped
cached TDX probe in IoLibInternalTdx.obj; the real image PvUefiTdxEnabled is @0x4111). It was a
PLACEMENT diff: image links PvUefiTdxProbeLib AFTER BasePerformanceLibNull (perf stubs), ours emitted
it before. One override op fixed it: PvUefiRuntimeDxe in-place 141/145->144/145, ndiff 731->641,
order 100%. Lone residual stays PvUefiRuntimeRegister's andl/xorl swap (see [[pvuefiruntime-register-state-struct]]).
