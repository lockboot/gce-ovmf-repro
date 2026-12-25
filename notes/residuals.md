# Residual registry — the last non-exact functions

Snapshot (main 8a955f8 / goog-repro tip 91f1f42db4, G243; clean build 2026-12-25): gate **100 IDENTICAL /
4 DIFF / 15 REBASED** of 119 modules, **12 of 1195 functions not byte-exact** across the 4 remaining
DIFF modules, 120649 differing bytes (from-source .fd: 120746 in 4 files). All sims and own-size deltas
below were re-measured on this build: sims from `make fnmatch`, deltas from `tools/clusterdrift.py`
with every function bracketed by resolved anchors on both sides (InstallQemuFwCfgTables needs the run
extended to PointerCompare). The per-function work method from here is tools/residual-method.md.

A function counts as non-exact when no address-normalized (masked) copy of its instruction sequence
appears anywhere in the target. Every residual here is a **subtle source or IR difference**: the two
builds compute the same thing and call the same helpers, but one small choice upstream of final
instruction selection differs — which value lives in which saved register, whether a constant is held
or recomputed, how one loop counts, or the order of a couple of argument checks. Where a source change
is known to move it, that is listed as an open lever. Where every behaviour-neutral source form tried
so far produces identical or worse output, that is stated plainly, and the concrete untried candidates
are named.

"own-size Δ" is the function's byte-size minus the target's (clusterdrift slot bracketing); "~0" means
slot-exact (body differs, size matches). The BdsDxe six are one contiguous cluster; its net size
difference is −0x28, and almost all of BdsDxe's 75972 differing bytes are the downstream position shift
of the `.text` tail from that cluster, not independent defects.

## Summary

| module | function | sim | own-size Δ | residual in one line |
|---|---|---|---|---|
| BdsDxe | GetBootInfo | 0.662 | −0x6 | image keeps `&Info` in a saved register for the whole body; ours recomputes the address per use |
| BdsDxe | FindBootCsvWithinDirectory | 0.673 | +0xa | ours spills the loop counter and `BufferSize` to two extra stack slots; image keeps both in registers |
| BdsDxe | CompareCsvTargetToBootLoader | 0.756 | −0x15 | two uninitialised-local zeroings and an entry-check reorder are reconstructed but held; remainder is register choice |
| BdsDxe | EmulateFallbackShim | 0.790 | ~0 | slot-exact; residual is which saved register holds the `BootInfo` struct base |
| BdsDxe | ReadFileToNewBuffer | 0.795 | −0x4 | small saved-register/slot choice around the read-size-then-read pattern |
| BdsDxe | ParseCsvAndAddBootOption | 0.883 | −0x13 | the success-path `Status = EFI_SUCCESS` store is reconstructed but held; remainder is register choice |
| QemuFwCfgAcpiPlatform | InstallQemuFwCfgTables | 0.564 | +0x3e | content identical; two by-address locals sit 8 bytes higher in the image frame, and a ~0x1ca DEBUG_ERROR/jump-table block cluster is placed early in the image, late in ours (lane6 dossier, lane4 review 2026-12-25) |
| QemuFwCfgAcpiPlatform | ApplyPcdWindowOverrides | 0.873 | ~0 | the MMIO-window accumulators land in different saved registers (symmetric, no liveness anchor) |
| SecurityStubDxe | PvUefiPkcs7GetSigners | 0.722 | ~0 (size-exact) | image keeps `CertStack` (3rd arg, verified by lane5 dossier + lane6 review 2026-12-25; earlier entries said `TrustedCert`) in a saved register for the whole body; ours spills it |
| SecurityStubDxe | IsCertHashFoundInDbx | 0.788 | +0x4 | image holds `EFI_ABORTED` in a saved register across the first call; ours recomputes it (one extra insn) |
| SecurityStubDxe | ~~Tcg2MeasureGptTable~~ (EXACT, G245) | 0.731 | +0x7 | measurement path reconstructed; remainder is a held-constant-vs-recompute and register choice |
| TdxDxe | TdxDxeEntryPoint | 0.880 | +0x2 | one extra `pushq $0x40`; the rest of the body is reconstructed and byte-aligned |

## BdsDxe — FallbackEmulationLib CSV boot cluster (6 functions)

Behaviour is fully reconstructed (helper identity, the 5×UINT64 `BootInfo` struct, the UTF-16 string
pool, the CRLF handling, the StrCaseCmp form). What remains per function is a register/stack choice, plus
two small reconstructions that are correct but held out of the tree because committing them alone (with
the rest of the cluster still off by a few bytes) would shift the module tail and raise its byte count;
they land when the cluster closes. The held reconstructions are saved at
work/lane2/bdsdxe-cluster-held.patch.

- **GetBootInfo** (0.662, −0x6). The image computes `&Info` once in the prologue and keeps that address
  in a saved register for the whole body (across three `OpenFile` calls, `OpenVolume` and
  `FindBootCsvDirectory`), zeroing and reading `Info` through it; ours recomputes `lea &Info` at each use
  (one fewer saved register, a 0x60 frame vs the image's 0x68, seven fewer instructions). Call set
  identical (18 direct + 4 indirect). Tried: route the uses through a pointer local
  (`EFI_FILE_INFO **InfoPtr = &Info`) — folds back to the recomputed address, byte-identical (the pointer
  is a constant and is propagated). Checked the static-helper form and did not build it: the image shows
  a single long-lived `&Info` pointer, not a repeated inlined helper body (`lea` appears once in the
  prologue, reused at every site), so that form does not match. Open: no behaviour-neutral source form
  found yet; the next candidate is an OUT-param helper (`STATIC … GetInfoInto(File, EFI_FILE_INFO **)`)
  only if the image turns out to re-establish the pointer per site, which it does not here.

- **FindBootCsvWithinDirectory** (0.673, +0xa). Same six saved registers both sides, but ours uses a
  0x10-larger frame = two extra spill slots: an up-counting loop index and `BufferSize`. The image keeps
  both in registers (it appears to count down or walk a pointer, reusing one register). The 7-vs-6
  `DebugPrint` count is a cold-block placement boundary, not a missing DEBUG. Open: reshape the loop so
  the index and `BufferSize` stay in registers the image's way (lane3 owns this; the loop-counter form is
  the concrete candidate).

- **CompareCsvTargetToBootLoader** (0.756, −0x15). Reconstruction identified and held: the image zeroes
  two extra stack locals (`ShimDataSize`, `LoaderDataSize`) and orders the entry null-checks
  `(CsvDir==NULL)||(BootLoader==NULL)||(FileName==NULL)`; applying both takes it from −0x15 to −0x8. Same
  frame and saved set as the image otherwise, so the −0x8 remainder is inside-block register choice. The
  DebugPrint tail-merge angle was ruled out cross-lane (branch-folding threshold sensitivity on ≤2-insn
  tails, not a source rule). Open: commit the held reconstruction with the cluster; no lever for the −0x8
  remainder.

- **EmulateFallbackShim** (0.790, slot-exact). `BootInfo` is a local struct whose address is passed to
  `GetBootInfo`; our source already reads its fields in place, matching the image. Residual is which saved
  register holds the struct base. Slot-exact, so it does not move the tail. Open: none found.

- **ReadFileToNewBuffer** (0.795, −0x4). The read-size / allocate / read-again pattern; residual is a
  small saved-register and spill-slot choice. Not decoded in depth (−4, within the cluster net). Open:
  none found yet.

- **ParseCsvAndAddBootOption** (0.883, −0x13). Reconstruction identified and held: the image sets
  `Status = EFI_SUCCESS` on the success path before the final `if (!EFI_ERROR(Status)) return`, where our
  source relied on the helper's return value; with it in, the function is slot-exact. Open: commit the
  held reconstruction with the cluster; the remaining sim gap is register choice, no lever.

## QemuFwCfgAcpiPlatform (2 functions)

- **InstallQemuFwCfgTables** (0.564, +0x3e). The fw_cfg loader-command dispatcher. A full
  call / jump-table / constant census is clean: both command-table switches have identical bounds (5 and
  4 cases), the 7 per-command indirect callbacks match in offset and order, and the struct-field accesses,
  direct-call, immediate-compare and constant counts all match — no missing case, check, call or use. The
  earlier "command pointer in a saved register + spill" finding no longer reproduces on this tip (both
  sides move rcx->rbp and spill it once; retired 2026-12-25). Verified facts now (lane6 dossier, lane4
  review): F1, the two by-address locals handed to the first fw_cfg call sit at 0xc8/0xa8(%rsp) in the image vs
  0xc0/0xa0 in ours (frame 0x168 both), earliest content divergence 0x68a0; F2, a ~0x1ca-byte DEBUG_ERROR +
  jump-table cluster placed early in the image and late in ours (net +0x3e). F1->F2 causality is a hypothesis.
  Open: escaped-local slot order follows address-take order, so the candidates are the order in which those
  locals' addresses are taken, or an extra/missing 8-byte local below them.

- **ApplyPcdWindowOverrides** (0.873 after G242, slot-exact). The MMIO32 / MMIO64 / IO / bus accumulators land in
  different saved registers than the image; they are symmetric values with no long-liveness anchor, so any
  forced assignment costs shuffle moves. Census (calls, immediates) identical. A `UINT8 MaxBusNumber`
  declaration move improved the body match but overshot the size. Open: no behaviour-neutral source form
  found yet; next candidate is a declaration-order (declswap) pass that lands the size exactly.

## SecurityStubDxe (3 functions)

- **PvUefiPkcs7GetSigners** (0.722, size-exact). The PvUefi marshalling wrapper for Pkcs7GetSigners.
  Content census clean (29 calls both sides, no missing/extra DEBUG, no constant or global-ref difference,
  181 = 181 instructions). The whole residual is one register anchor: the image keeps `TrustedCert` (the
  5th argument) in a saved register for the whole body, where ours moves it to a scratch register and
  spills it, then shuffles the callee-saved slots. Tried (lane6): a liveness pin on `TrustedCert`
  (no-op — clang already keeps it live), an explicit register binding (no-op under this optimisation
  level for a non-loop value), caching the `Initial*` sizes instead of re-reading (0.643, worse), sinking
  the live range into the else branch (0.799, worse), field-choice changes (worse). The arg-check-order +
  `== SUCCESS` lever that flipped the sibling `X509GetTBSCert` does **not apply here**: that lever acts on
  an `X > INT_MAX` range-check and an `EFI_ERROR` comparison, and this wrapper has neither — its only
  entry checks are the two pointer null-checks, already in the image's order, and all status tests are
  `RequestSize == 0` (the image form). The crypt-library `Pkcs7GetSigners` that did carry the INT_MAX
  pattern is already byte-exact on this tip. Also tried (this lane, one build): swapping `TrustedCert`
  ahead of `CertStack` in both null-checks (a behaviour-neutral operand reorder, the only construct the
  arg-check-order lever maps to here) — 0.722 → 0.713, a slight regress, confirming the lever does not
  re-color `TrustedCert` into the saved register. Open: no behaviour-neutral source form found yet (the
  register anchor has no source handle at this optimisation level). Correction (lane5 dossier, verified by lane6 review incl. a decompressed whole-image search, 2026-12-25): there is no sibling copy. The function is
  compiled only under PVUEFI_INSTANCE_CRYPT (PvUefiLib.c), which only SecurityStubDxe links; the
  byte-exact one is the different BaseCryptLib `Pkcs7GetSigners` that calls it. The dossier also places
  the register anchor on `CertStack` (3rd arg), not `TrustedCert`, so the pins listed above targeted
  a different value (the in-tree pin at PvUefiLib.c:1299 holds StackLength, identical on both sides) and
  should be re-run against `CertStack`. The image also spills CertStack to 0x38(%rsp), but late (0x72ee)
  after holding it in r15; ours spills at entry and holds the live copy in rsi.

- **IsCertHashFoundInDbx** (0.788, +0x4). Verified facts (lane4 dossier, lane5 review, 2026-12-25): F1, the
  image places the FreePool(HashCtx) + EFI_ABORTED cleanup (reached only by the HashInit/Update/Final failure
  trio) as a cold block after retq, so the success path falls through; ours keeps it inline and needs one extra
  jmp (the +4). F2, the image keeps EFI_ABORTED in scratch rax and rematerialises it at that exit; ours holds it
  in callee-saved r14 across X509GetTBSCert. (An earlier entry here had the two sides swapped.) Governing
  fact: every other function in the DxeImageVerificationLib object, including the GCE-modified
  IsForbiddenByDbx and IsSignatureFoundInDatabase, is byte-exact, and IsCert is standalone (external, not
  inlined, stock prototype). So the image's IsCert source differs from ours, although ours equals
  edk2-stable202302. Ruled out (lane5 ledger): upstream revisions (c230c002ac built, no-op; no post-CVE
  revision differs in codegen), branch-probability hints (no-op), exit/label restructurings (dedicated
  abort label, shared Abort: label; both reduce to the same IR), constant pins (move size, wrong direction).
  Built and ruled out on 2026-12-25 (lane5 ledger O1-O4): late Status init, found-flag/default-success with a
  cold Abort exit, literal return in the mainline exit (all reduce to the same IR as ours), and hoisting the
  length arithmetic above the HashCtx AllocatePool (-1 byte, but the image computes it after FreePool, as ours
  does; reverted). Per-value use counts match (EFI_ABORTED 2/2, calls 14/14). Held at +4; open: what source
  structure makes clang treat the hash-failure exit as cold in the image.

- **Tcg2MeasureGptTable** (0.731, +0x7). The measurement path is reconstructed (measure the GPT to the CC
  log, and, when the PCD is set, also to the TPM) and committed. (Correction, lane6 dossier 2026-12-25: there is no liveness pin in
  DxeTpm2MeasureBootLib.c on the tip; an earlier entry here said one was kept in tree.) The +7 remainder is a held-constant-vs-recompute
  and register choice of the same family as the PeImage measurer (now byte-exact). Open: a declaration-order
  (declswap) pass is pending on lane4; no other behaviour-neutral form found yet.

## TdxDxe (1 function)

- **TdxDxeEntryPoint** (0.880, +0x2). The body is reconstructed and byte-aligned; two earlier behaviour
  differences landed — reading the TD feature word directly from the escaped `SysReturnData` struct for the
  first two feature tests and caching only where the image does (the escaped-struct lever, −193 bytes), and
  un-hoisting the X2APIC selector constant (the hoist-break lever). A register pin to swap `&SysReturnData`
  into the image's saved register was tried and failed (it controls the value's register, not the address
  computation's destination, so clang computes the address into scratch and copies, +1 insn). The +2
  residual is one extra `pushq $0x40` from a short branch-tail that merges differently; it was studied
  cross-lane (negative) and size-beam searched over statement/declaration reorders (negative). Open: none
  known — a subtle source/IR difference in block layout, coupled to the branch-folder's tail-merge
  decisions rather than to any source construct.

## What moves these next

Concrete, source-level, behaviour-neutral candidates (no compiler-flag or toolchain changes):

1. **Commit the two held BdsDxe reconstructions** with the rest of the cluster — ParseCsvAndAddBootOption's
   success-path `Status = EFI_SUCCESS` and CompareCsvTargetToBootLoader's two extra local zeroings +
   entry-check reorder. Both are correct today; they are held only because landing them in isolation
   raises the module byte count.
2. **FindBootCsvWithinDirectory's loop-counter form** — reshape the loop so the index and `BufferSize`
   stay in registers as the image keeps them (lane3).
3. **The hoist-break pin on IsCertHashFoundInDbx's `EFI_ABORTED`** — the technique that aligned
   TdxDxeEntryPoint's X2APIC selector, not yet applied to this constant.
4. **A declaration-order pass on ApplyPcdWindowOverrides and Tcg2MeasureGptTable** (the latter pending on
   lane4) to land their sizes exactly.

The remainder (GetBootInfo, EmulateFallbackShim, ReadFileToNewBuffer, InstallQemuFwCfgTables,
PvUefiPkcs7GetSigners, TdxDxeEntryPoint's last 2 bytes) are value-placement differences — which saved
register holds a given pointer or constant — for which no behaviour-neutral source form has been found
after the levers above; they are the hardest-won bytes and are recorded here so the state is visible.
