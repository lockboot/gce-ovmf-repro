---
name: external-linkage-emission-order
description: "clang emits EXTERNAL (non-static) functions eagerly in source-definition order; STATIC ones lazily at first reference. Flipping a function's linkage reorders its .text slot with no ABI change."
metadata:
  type: reference
  modified: 2026-12-25T18:04:07.302Z
---

Under -ffunction-sections -Oz (the target's clang), a function's .text emission slot depends on LINKAGE:
- STATIC function -> emitted LAZILY at its FIRST REFERENCE (e.g. the slot in a protocol/method table,
  or the first call). So a set of static functions referenced only from a struct come out in the
  struct's field order.
- EXTERNAL (non-static) function -> emitted EAGERLY at its DEFINITION, in source order, at the front.
So changing a function static<->external REORDERS its .text position WITHOUT changing behaviour or ABI
(a protocol struct still points to it). GCE/the image makes many PvUefi* functions external (see
[[external-linkage-levers]] G109/G120; lane5 G180 proved it for data ordering).

LEVER (G166, lane3, PvUefiRuntimeDxe): the five PvUefiRuntime methods were STATIC, so clang emitted them
in mRuntimeProtocol field order (Commit, Query, RegisterEntry, Export, Begin) -- wrong vs the image.
Dropping STATIC on Commit/Export/Begin/Ready (LINE-NEUTRAL: STATIC sits on its own line, blank the
keyword -> empty line, no __LINE__ shift) made clang emit them in DEFINITION order, landing Commit/
Export/Begin in the image's order (targetorder LCS 94.3%->97.1%). No ABI change; no name collisions
(check first, the CpuDxe lesson). Committed as a G-row (source linkage) even though ndiff was ~flat --
the module's residual mass was elsewhere (.data + a non-exact fn), but the ORDER is now correct.

FOLLOW-UP (G167, lane3, 2c4402c703): external linkage alone is not enough -- also need the DEFINITION
at the right source POSITION. Ready was external (G166) but defined before Commit, so it emitted too
early. Moved Ready's body to between Export and Begin and left a forward declaration at the old site
(Commit references Ready). linelogic confirmed all 10 ASSERT __LINE__ unchanged (the move was above the
#line-pinned asserts). .text order became Commit/Export/Ready/Begin = image; LCS 97.1->98.1% (103/105).

Caveats learned:
- To place a function at a SPECIFIC slot you need BOTH external linkage AND its definition at the right
  source position (external = definition order). If the def is at the wrong line, you must move the body
  (watch __LINE__ if the file has aligned ASSERTs -- a move WITHIN a line-range that leaves everything
  past the aligned block unshifted is safe; net lines removed-before == added-before the anchor).
- The ENTRY_POINT is already external but does NOT go last: it is referenced early (AutoGen
  ProcessModuleEntryPointList) and its body references the static handlers, which then emit AFTER it.
  So "entry point last" is structurally blocked unless the handlers are referenced from elsewhere.
  CONFIRMED NEGATIVE (lane3, post-G167): externalizing the 6 handlers that trail PvUefiRuntimeDxeInitialize
  (VariableLockRegister, RuntimeRegistered, RuntimeLocked, ReadyToBoot/ExitBootServices/KernelPageTables
  Handler) gave NO LCS gain (stayed 98.1%) and +3 ndiff -- reverted. DxeInitialize stayed out-of-place.
  Don't chase entry-point-last by flipping its callees' linkage without first checking the target-order
  POSITION of the entry point (it may not be strictly last in the image).
RE-CONFIRMED (G174 attempt, lane4): mapped every PvUefiRuntimeDxe fn to its target addr (order.py in
scratch) -- the image order IS DxeInitialize LAST (tgt 0x058c0, after RegisterEntry 0x05865). So
entry-point-last is genuinely the image's order, not a mis-read. Re-ran the 6-handler externalize: this
time it DID land DxeInitialize last, but module matching 7139->7104 insns (WORSE) because it scrambles
the MIDDLE. The real crux: external PvUefiRuntimeRegistered/Locked emit LAST in our build yet are EARLY
in the image (Registered is literally first, tgt 0x05651) -- that directly contradicts the "external =
eager/def-order/front" model, so the model is incomplete and the within-object order here is not cleanly
steerable by linkage. The sole non-exact FN, PvUefiRuntimeRegister (0.957), is a scheduler tie-break: the
image hoists `xorl %ecx,%ecx` (0-materialization for a BOOLEAN state store) before an `andl`; store
order otherwise follows source order and is not operand-steerable. Parked per lane1 ("if it doesn't move,
park") as subtle source/IR differences. Needs the real emission-order model (why external small fns go
last) before any further attempt.

MODEL (G174, lane4; controlled scratch-TU experiments with the pinned clang, full write-up in
work/lane4/notes/emission-model.md). clang emits per-function .text COMDATs in this order:
  1. Functions reachable from EXTERNAL (non-static) GLOBAL-VARIABLE INITIALIZERS, first, in the order
     references are encountered (external globals visited in def order; within an initializer in field
     order), each followed by its callees depth-first.
  2. Then remaining functions in DEFINITION order, each followed by its not-yet-emitted callees DFS (a
     callee defined after its caller is pulled up to right after it; one defined before stays put).
  3. STATIC global initializers do NOT drive emission (lazy) -- their members fall to def order (rule 2).
  4. Static-unreferenced -> inlined/DCE'd.
DECISIVE PAIR: same table {M3,M1,M2}, def M1,M2,M3 -> EXTERNAL table emits M3 M1 M2 (table order);
STATIC table emits M1 M2 M3 (def order). So "what makes a small external fn emit EARLY" = being
referenced by an EXTERNAL global initializer (a protocol vtable); field order of that vtable = emission
order. This EXPLAINS & SUPERSEDES the "entry-point-last structurally blocked" note above: the real
blocker was that PvUefiRuntimeDxe's mVariableLock/mRuntimeProtocol vtables are STATIC, so they give no
order control. Validated on the module: dropping STATIC on both moved their members (VariableLockRegister/
Query/RegisterEntry) early, matching 7139->7149. Not a full fix there because the IMAGE pulls
Registered/Ready/Locked early too -> the image references them from an external vtable our source lacks /
orders differently (a PVUEFI_RUNTIME_PROTOCOL struct-membership reconstruction, handed to lane1).
LEVER for the whole .text-order class: to place F early, reference it from an EXTERNAL vtable; reorder
the vtable's fields to reorder F's slot; static->external to turn rule 3 into rule 1 (line-neutral: blank
the STATIC token, watch aligned ASSERT __LINE__).

IR-VERIFIED (G174, lane4): the built .text order == the optimized-IR `define` order (dump via
`clang @cc_resp.txt -emit-llvm -S` with pinned clang in the build container; see dumpll recipe in
work/lane4/notes/emission-model.md). Each define's linkage tag decides: `hidden`=external (emit first,
in DEFINITION order -- by the real body, not a forward decl), `internal`=static (emit LAZILY as a DFS
callee right after the function that first references it). A static vtable does NOT pull its members
early even when its ADDRESS is taken (passed to Install* in the entry point) -- the members emit as DFS
callees at that late reference. This predicted PvUefiRuntimeDxe's order EXACTLY. To match the image
there (DxeInitialize LAST, Registered FIRST): make 7 functions external (Registered, Locked, ReadyToBoot,
ExitBootServices, VariableLockRegister, Query, RegisterEntry -- static in ours) AND reorder their bodies
to the image's def order. Large refactor (bodies move past 10 aligned ASSERTs -> needs #line realign);
flagged to lane1. The model itself is the reusable deliverable for every .text-order item.

EXECUTED (G174 aadb139486, lane4): dropped STATIC on the 7 image-external functions + reordered the 14
bodies to the image def order, DxeInitialize last. Its 10 asserts stayed pinned by the EXISTING absolute
`#line` directives (they move with the body; DxeInitialize must be physically last, which it is) -- so
the OTHER 13 functions (no asserts) reordered freely with NO #line needed. The 15 PvUefiRuntimeDxe.c
functions now emit in the image's exact order (module LCS 7139->7210). Robust reorder = brace-tracking
parser (handle fwd-decls ending `);`, and `__attribute__((noinline))` in the head walk-back) + dry-run
before writing; git reverts any corruption. KEY LESSON: matching the .c function order did NOT make the
module byte-identical (still 12891 bytes): ~188 of 216 unmatched insns are the LINKED LIBRARY functions
in a different LINK order (object-order lever, [[text-order-is-object-level]] / override table, NOT
source), plus a ~28-insn content gap (image has more .text) and PvUefiRuntimeRegister's xorl scheduling.
So emission-order (source linkage+def-order) and link-order (object order) are TWO SEPARATE .text-order
levers; a module needs both to reach byte-identity. The protocol vtables were already byte-identical to
ours -- the fix was purely linkage + def-order, exactly as the model predicted.

Same family as [[string-pool-order-lever]] / override-table [[override-table-order-workflow]] -- order
fixes that are correct-for-byte-identity even when a module won't flip yet.

LEVER -- static-helper deferral to place a function LATE in-TU (lane3, SecurityStubDxe
PvUefiIsConfidential, 2026-12-25, user-approved; CONFIRMED by scratch TU + real build): to make an
EXTERNAL function emit at its own LATE definition slot (not get DFS-pulled early by an early external
caller, rule 2 / E2), route every EARLY external caller's reference through a STATIC pass-through
wrapper and define the target late. Clang defers STATIC function BODIES to end-of-TU
(CodeGenModule::Release -> EmitDeferred), so a reference that lives ONLY inside a static helper's body
is not seen until after the late external definition has already fixed the callee's slot. At -Oz the
wrapper inlines away (no leaked section) so the callers' bytes are UNCHANGED, and the callee stays
same-TU so bitwise-& return-range IPA is preserved (no andb). Decisive scratch pair: ext A->static
h->ext C, C defined last => order A..C (C late); ext A->C direct => A C .. (C pulled early).
Applied: added `STATIC BOOLEAN PvUefiIsConfidentialDeferred(VOID){return PvUefiIsConfidential();}`,
pointed PvUefiCall/AllocateAndCopyToSharedPages/CopyFromSharedPages/FreeSharedPages at it (left the
already-static RequestInPlace's call direct), moved PvUefiIsConfidential's external def to end-of-TU
(post-X509 fns all DCE'd, so it lands right after X509GetTbsCert = the image slot 0x7582). Result:
ndiff 4127->21, order mover gone, callers all fncmp-EXACT, gate 101 identical. This SUPERSEDES the
"IsConfidential not source-reorderable" conclusion -- it IS, via static-helper deferral. (Residual 21
bytes were two UNRELATED pre-existing gaps: a UefiMemoryAllocationLib AllocatePages/Runtime-pages
.text order swap, and mRequestWrapper 4 bytes low in .bss.) See [[pvuefilib-object-split-design]]
(why crypt must keep IsConfidential in-TU).

LIMIT confirmed (lane3, SecurityStubDxe IsConfidential, 2026-12-25): an lld --symbol-ordering-file
(gen-symorder.py) is NOT a reliable single-.text-function reorder for a big module.
(1) gen-symorder.py's regex only captures `.text.<name>` sections; a module with bare `.text` input
sections (hand-asm objects: IoFifoSev, BaseLib CpuId, BoringSSL asm -- 12 here) misses them, and lld
then front-loads the listed ones and shoves the unlisted bare `.text` to the end (catastrophic, diff
at the PE header). A COMPLETE file (one representative symbol per section, every section, built by hand
from the .map) does place the target function correctly (order movers -> None). BUT (2) --symbol-ordering-file
orders by SYMBOL NAME, so a DUPLICATE static name across objects (AllocatePageTableMemory in two objs here)
can't be placed at its two slots -- lld co-locates them (a hard limit), and (3) lld's contiguous repack of
the listed symbols doesn't reproduce the natural inter-section layout for the crypto/asm region (a +0x100
shift of 116 fns here), so it introduces more diff than the one mover it fixes. Reorder a single function
in a large duplicate-bearing .text via a SECTION-level mechanism (link script / object order /
[[override-table-order-workflow]]), not a symbol-ordering file. Also: clang pins an external function's
.text slot at its first EXTERNAL caller's codegen (static callers are deferred and don't anchor) -- this is
rule 2 of the MODEL above; so a predicate called by an early external function (PvUefiIsConfidential <- PvUefiCall)
cannot be pushed late in-source, and if it must stay in-TU (bitwise-& return-range IPA, [[pvuefilib-object-split-design]])
it is not source-reorderable at all.
