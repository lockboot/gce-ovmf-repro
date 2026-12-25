---
name: secmain-boringssl-order
description: "SecMain's remaining 400-byte residue is a BoringSSL mem.cc emission-order (revision) difference, not fixable per-module"
metadata:
  type: project
  modified: 2026-12-24T20:53:28.854Z
---

SecMain (after G190) is 249/249 functions byte-exact, function order 100%, but still DIFF by 400
bytes (same size). Root cause (lane6, verified in source): BoringSSL mem.obj emits the out-of-line
copy of `static inline OPENSSL_memset` (crypto/internal.h:870) at its FIRST USE in mem.cc. Our
mem.cc first-uses it in OPENSSL_zalloc (mem.cc:224), defined BEFORE OPENSSL_cleanse (mem.cc:298), so
memset lands before cleanse; the image has cleanse first. First .text divergence 0x72f7 is the
misplaced memset; the rest of .text is masked rip-displacement cascade. Plus a few 1-5 byte .data
alignment gaps (gapwalk: GUIDs/PCDs, mExceptionNameStr).

REVISION HYPOTHESIS TESTED AND REFUTED (lane6): BoringSSL 5904052d04 "Remove uses of static inline
in C++" flips OPENSSL_memset static inline->inline (image-era main 2026-07-31 @1a5078d3 has it).
Flipping only that one decl and rebuilding all crypto REGRESSED TdTcg2Dxe (IDENTICAL->DIFF 175B) and
worsened SecMain (400->44539B); gate 97/9/13->96/10/13. Decisive: external-inline memset would match
the image's TdTcg2Dxe but diverged, so the IMAGE USES STATIC INLINE memset like our pin 7df46880 (its
BoringSSL is near our pin, NOT 2026-07 main; a full bump would regress the exact crypto modules).
Reverted, no commit.

So: same source order + same static linkage, yet the image's shared mem.obj emits cleanse before
memset = a clang emission-POSITION difference for the static-inline out-of-line copy (or a build
flag), same class as other parked compiler-emission residues -- NOT a source/revision fix. mem.obj is
SHARED (built once); NO per-module lever (override table reseats whole instances, not sections in one
object). TdTcg2Dxe links only BcmSha.obj's memset copy, not mem.obj's cleanse, so can't cross-check.
SecMain is the only module where this is the blocker.

SOLVED (lane6, B100, user said carry a patch 2026-12-25): the fix is to MOVE OPENSSL_zalloc after
OPENSSL_cleanse in crypto/mem.cc (pure 8/8-line move; memset stays static inline). Then cleanse is
the first out-of-line user of the static-inline memset, so clang emits memset's section AFTER cleanse
in the shared mem.obj, matching the image. Verified: SecMain flips DIFF->REBASED (byte-identical in
FV), AmdSevDxe/DxeCore/TdTcg2Dxe stay IDENTICAL, no DIFF crypto regresses, baseline IDENTICAL, gate
97/9/13 -> 97/8/14, substituted 9->8. NO public BoringSSL revision has this order (zalloc precedes
cleanse 2023-2026; only pre-2023 refs differ, non-viable; the 2026 static-inline->inline change
5904052d regresses TdTcg2Dxe), so it is the image's INTERNAL BoringSSL arrangement, carried as
(ours). Delivered as a build-time patch keeping the submodule pinned at 7df46880:
work/lane6/notes/proposed-patches/boringssl/0001-mem-zalloc-after-cleanse.patch +
work/lane6/notes/boringssl-patch-mechanism.md (Makefile `patches` hook draft + resync/merge
dirty-submodule caveat). Fork-commit route also available (boringssl branch lane6-mem-order
618a0e7e). lane1 to wire the mechanism. See work/lane6/notes/secmain-order-residue.md. Related:
[[recurring-64-byte-delta]] (SecMain +-64 .text class), [[sev-cluster-liborder-wall]],
[[secmapapic-ir-diffs]] (G190, the code part, done).
