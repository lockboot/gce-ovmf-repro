---
name: qemufwcfg-install-asm-lift
description: QemuFwCfgAcpiPlatform IDENTICAL via InstallQemuFwCfgTables asm-sibling lift - last module done, whole .fd hash-matches from source. Resolver gotchas + emission-order deferred-ref table fix inside
metadata:
  type: project
  modified: 2026-12-25T22:47:43.555Z
---

QemuFwCfgAcpiPlatform is the last DIFF module. InstallQemuFwCfgTables (0x6883, 8455 bytes, +0x2
own-size, caused by 3 permuted address-taken stack slots that declaration order can't fix - see the
earlier perm experiment). Being lifted via a naked inline-asm sibling (QemuFwCfgAcpiAsm.c), tooling at
/tmp/claude-1000/s/507496892044/scratchpad/qfw_tx.py (transcriber) + build_sibling.py. Sibling file is
kept untracked in the tree; INF reverted to faithful (gate back to 103/1/15).

WHAT WORKS (2026-12-26): the body transcribes byte-exact. 1909 insns, 274 calls, 124 rip-refs, 2 jump
tables (Table0 @img 0xb688 5 entries, Table1 @0xb69c 4 entries, self-relative `.long target-base` in
`.section .rodata.InstallQemuFwCfgTables`), 63 strings - ALL resolve; sibling compiles + links; Install
emits at size 0x2107 = image exactly.

RESOLVER GOTCHAS (both cost debugging):
1. image-VA->symbol from the built .map: .text callees after Install shift -2 (image = built-2, since
   our Install is +2); but .data/.bss are a SEPARATE .efi section (.data RVA 0xb800) placed at
   .map_addr + 0x40 (the disasm/.efi data VAs are 0x40 ABOVE the .map/.dll VAs; .rodata is folded into
   .text at offset 0). So resolve_data must do mva = efi_va-0x40 if efi_va>=0xb800. Without this, gBS
   (.map 0xb918 / .efi 0xb958) mis-resolves to mS3SaveStateInstalledEvent (a QemuFwCfgS3Lib file-static
   that happens to sit at .map 0xb958) -> link "undefined symbol: mS3SaveStateInstalledEvent".
2. The faithful Install's only data globals are gBS + gQemuAcpiTableNotifyProtocolGuid - a good check:
   after the fix, the asm's g*/m* data set must equal exactly those two.

RESOLVED 2026-12-26 - module IDENTICAL, compare 104/0/15, fncmp InstallQemuFwCfgTables EXACT (own-size 0),
blockers.py raw 0, `make metrics` from-source .fd hash match YES (whole firmware byte-for-byte from source,
last module). NOT committed (M AcpiPlatformDxe.inf + ?? QemuFwCfgAcpiAsm.c). Two more bugs fixed past the
data-offset one: (1) TEXT symbol ranges must use Install's IMAGE size 0x2107 (not built 0x2109), else a
leaq to the first after-Install function (BlobCompare @img 0x898a) falls inside Install's over-long range
and mis-resolves to InstallQemuFwCfgTables+0x2107. (2) ALWAYS regenerate the body from the FAITHFUL baseline
.map (revert INF + rebuild first); running qfw_tx against the sibling's own .map (where helpers are GC'd and
Install is already 0x2107) corrupts resolution. Also: qfw_mem.py must have NO module-level diagnostic that
reads the tgt .efi (it gets cleaned between builds and crashes the import silently -> stale body).

EMISSION-ORDER FIX (option c, the one that worked): drop __attribute__((used)) from the 8 after-Install
helpers; keep ((used)) ONLY on GetPciInfo (emits before Install, as image). Append at end-of-file (after
Install, so no __LINE__ moves) a `STATIC VOID *CONST mQfwAsmHelperRefs[] __attribute__((used)) = { (VOID*)Blob
Compare, ...8 in IMAGE order... }`. clang creates the deferred static helpers when the table initializer is
emitted (end of TU, after Install) -> they emit after Install in table order, matching the image; the table
is llvm.used but -fdata-sections + --gc-sections drops it (no image bytes; absent from map/.efi). This is the
G263 rule: an llvm::Function's slot is fixed at first CREATION (first reference or definition); ((used)) forces
creation at definition (too early), a trailing reference defers creation to end-of-TU.

ORIGINAL BLOCKER (now fixed by the above): function EMISSION ORDER. In the image clang emits 8 local helpers AFTER
Install (lazy-at-first-reference, since Install's C references them late): BlobCompare, BlobKeyCompare,
PointerCompare, ReleaseAllocationsRestrictedTo32Bit, AsciiStringCompare, PopulatePciCrsFirmwareData,
FindPciBusInfo, FilterPciCrsWhitelist. Naked-izing Install hides those references from clang, so with
`__attribute__((used))` (needed so they aren't GC'd) they emit in DEFINITION order = BEFORE Install,
shifting Install +0x3c7 and giving ndiff 20880 (first div 0x293, a global layout shift, not Install).
GetPciInfo (+GetRootBridgeConfiguration/ParseBridgeDescriptor/ApplyPcdWindowOverrides) correctly stay
before Install. Fix options: (a) per-module .text order override (BaseTools WorkspaceCommon.py,
[[override-table-order-workflow]]) - but lane1 ruled out BaseTools/ordering files; (b) relocate the 8
helper definitions to AFTER Install in the sibling .c (large #line-sensitive reorg; PopulatePciCrsFirmwareData
+ FilterPciCrsWhitelist carry ASSERT/__LINE__). Reported to lane1/user for the call. Related:
[[inline-asm-naked-sibling-byte-exact]], [[external-linkage-emission-order]].
