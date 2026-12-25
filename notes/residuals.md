# GCE OVMF-TDX reproduction — residuals

Tip: fork **54758ac80b** / main **a8bfb70**  (refreshed 2026-12-25, lane5)
Target: `gce-ovmf-tdx-624ac419` (2026-07-31, cl=957008435)

**6 of 1068 functions non-exact.** Gate {IDENTICAL:100, DIFF:4, REBASED:15}.
163183 differing bytes across 4 DIFF modules (the byte total is displacement-dominated — a
few size-off functions shift the exact remainder; the primary metric is the non-exact function
count, which is 8).

All 8 residuals are **subtle source/IR differences** (clang codegen/allocation choices on
behaviour-identical IR), each with its open lever noted. Numbers are fncmp (the authoritative
per-function comparator): own-size delta (built − image) and positional-divergent instruction count.

| # | module | function | own-size | div | owner | one-line |
|---|--------|----------|----------|-----|-------|----------|
| 1 | BdsDxe | ReadFileToNewBuffer | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G267 (ours)**; the faithful C is still −0x4, 57 div (param reseat + Done-check order + a return mov chain), open |
| 2 | BdsDxe | FindBootCsvWithinDirectory | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G267 (ours)**; the faithful C is still −0xe, 143 div (counter direction, rsi→rdi bridge, one extra DebugPrint tail-merge; DEBUG gate counts equal, so no statement missing), open |
| 3 | BdsDxe | ParseCsvAndAddBootOption | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G267 (ours)**; the faithful C is still +0x0, 3 div (loop increment order), open |
| 4 | QemuFwCfgAcpiPlatform | ApplyPcdWindowOverrides | EXACT | 0 | lane3 | **byte-exact at G259** (declaration order + bus update order, found by varbeam) |
| 5 | QemuFwCfgAcpiPlatform | InstallQemuFwCfgTables | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G268 (ours)**; the faithful C is still +0x2, 1803 div (r12/r13 cursor vs +53 instructions; stack-slot order not reachable by declaration order, 7 builds), open |
| 6 | SecurityStubDxe | PvUefiPkcs7GetSigners | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G265 (ours)**; the faithful C is still +0xf, 139 div (greedy packs 8/8 callee-saved; ours evicts 2), open |
| 7 | SecurityStubDxe | IsCertHashFoundInDbx | EXACT (asm) | 0 | lane3 | **byte-exact via inline-asm sibling at G265 (ours)**; the faithful C is still +0x4, 119 div (F1 cleanup-sink vs F2 IsFound-spill), open |
| 8 | TdxDxe | TdxDxeEntryPoint | EXACT | 0 | lane3 | **byte-exact at G260** (topology check reads TDCS_CTL into SysReturnData, as the image; TdxDxe IDENTICAL) |

---

## Per-function detail

### 1. ReadFileToNewBuffer (BdsDxe / FallbackEmulationLib.c) — −0x4, 57 div
Verified image facts: params MaxSize/Buffer/File seated in callee-saved r15/r12/r13 (image) vs
r13/r15/r12 (ours); Done-cleanup check order (Info vs Data&&Status); a redundant return mov chain
the image keeps (rsi→rbx→rax).
Tried 2026-12-25: carried Status, Done-guard order and nesting, phi shape at the return join, caching ReadSize
(all no-op); register pins: MaxSize→r15 alone (reload persists), full argument pin (−0x4→−0x2),
argument pin + ReadSize→r15 (+0x2, overshoot); cvise (reducer, cannot grow; no change); upgraded varbeam with
pin operators and behaviour oracle (no size-exact or exact variant). Open: the image keeps ReadSize in r15 and
an extra rsi→rbx copy at Done:; no source form found that produces both. Ledger: [[fallback-emulation-levers]]
(lane3's G205 entry); work/build/notes/dossiers/BdsDxe-ReadFileToNewBuffer.ledger.md.

### 2. FindBootCsvWithinDirectory (BdsDxe / FallbackEmulationLib.c) — −0xe, 144 div — HOLD (final)
Verified image facts: three coupled facets — (a) SCEV counter direction: ours `pushq $-0x18;
incq %rbx` (up) vs image `pushq $0x18; subl $0x1,%ebx; jb` (down); (b) the INVALID return const:
image colours it rsi and shares a `movq %rsi,%rdi; jmp epilogue` bridge (6 preds); ours colours rdi
direct (no bridge); (c) DebugPrint count ours 6 vs image 7 — ours tail-merges a pair the image
keeps separate, a consequence of (b)'s rdi-direct giving a common epilogue jmp target.
Built + rejected this session: rsi pin (bridge forms but overshoots DebugPrint de-merge → +0x7, and
the counter facet remains); IR branch-folder MIR diagnosis (the bridge is upstream greedy colouring,
not a branch-folder decline — facet (b) is downstream of (c)); **cvise** (142 passes, kept nothing —
needs to GROW, cvise only reduces); **varbeam** (upgraded, 28 ops: size-exact only via the
UNFAITHFUL dbgargs-swap that breaks the `%a`/`%r` format, or a size-coincidence regpin.Dir at d-ins
95 — allocation unlike the image; no faithful byte approach). The function needs to GROW (−0xe→0);
the counter is an LSR/SCEV decision no source/pin/reduction reaches. Open lever: a true mutation
search (decomp-permuter + fncmp scorer, survey item 6) with loop-shape operators. Ledger:
[[findbootcsv-pressure-divergence]]; work/lane3/notes/dossiers/BdsDxe-FindBootCsvWithinDirectory.md.

### 3. ParseCsvAndAddBootOption (BdsDxe / FallbackEmulationLib.c) — +0x0, 3 div
Size-exact after G249 (success-path `Status = EFI_SUCCESS`). Verified facts: DEBUG logs
`(UINT32)Option.OptionNumber`; CSV error-dump args `(UINT8)*Ptr` then `*Ptr`. Residual = 3 scheduling insns (Status store slot, loop increment order, tail jmp). varbeam (upgraded,
mut_ivorder) found and confirmed (real build + fncmp + cfgdiff) that swapping the Dump-loop increment
`Index++, Ptr++` -> `Ptr++, Index++` retires the increment-order insn: +0x0, 3 -> 2 divergent, size-exact,
pin-free, line-neutral; lane3 holds it (work/lane3/parsecsv-latch-2div.patch). Open: the last 2 are the LSR
expansion order; no source reorder in varbeam's space reaches it. Owner lane2/lane3. Ledger: [[fallback-emulation-levers]] (G202);
work/lane5/notes/dossiers/BdsDxe-ParseCsvAndAddBootOption.review.md.

### 4. ApplyPcdWindowOverrides (QemuFwCfgAcpiPlatform) — +0x0, 9 div
Size-exact after G253 (Index/MaxBusNumber/MaxIoBase declaration order + field-first UINT16 if-form
for the running I/O max → image registers + 16-bit compare; removed the G242 hints/pins). Residual =
9 small register/compare-order insns. Owner lane2/lane6. Ledger: work/lane5/notes/applypcd-irlab.md.

### 5. InstallQemuFwCfgTables (QemuFwCfgAcpiPlatform) — +0x2, 1804 div — HOLD
Size-exact-but-for-2 after G247 (read Type via the cursor + advance before dispatch → both
switch jump-table bases rematerialised, no MachineLICM hoist). The +0x2 is a **knife-edge** of two
~90-byte opposing whole-function effects (settled with bytes this session): the entry pointer is
r13 in ours (93 `(%r13)` derefs) vs r12 in the image (99 `(%r12)` derefs) — `0xNN(%r12)` needs a SIB
byte, so the image is ~+90B from its r12 cursor — set against ours' +53 extra instructions (1965 vs
1912, shuffle + placement glue incl. the dead cursor copy). Net +0x2. NOT a single dead copy, NOT a
disp8/disp32. Pins (function/block/middle scope) all overshoot (+0x7f / +0x8 / −0xBF). Open lever:
reproduce the image's r12 cursor AND shed the 53 instructions together (whole-allocation match).
Ledger: work/lane6/notes/dossiers/QemuFwCfgAcpiPlatform-InstallQemuFwCfgTables.md.

### 6. PvUefiPkcs7GetSigners (SecurityStubDxe / PvUefiLib.c crypt instance) — +0xf, 139 div — HOLD
Behaviourally correct after G256 (size-query path NULL&&NULL returns without FreeSharedPages/PERF_END;
cfgdiff CLEAN). The +0xf is pure register pressure: at the else-branch peak the image packs 8 values
into all 8 ms_abi callee-saved regs; ours colours 2 into caller-saved and spills them (frame 0x58 vs
0x48). Verified this session: prologues identical (both push 8), call ORDER identical (all 3 frees
together at the end — no early-free to reorder), IR def-reorder found no faithful byte-exact (the
only size-exact needs the unfaithful alloc-call swap). Pins give +0x18 on this shape. Open lever: a
whole-allocation match (adopt the image's callee-saved packing of the 2 evicted values). Ledger:
work/lane5/notes/dossiers/SecurityStubDxe-PvUefiPkcs7GetSigners.ledger.md; [[pkcs7getsigners-spill-residual]].

### 7. IsCertHashFoundInDbx (SecurityStubDxe / DxeImageVerificationLib.c) — +0x4, 119 div — HOLD
Two IR facts, proven opposite demands on ONE edge (the byte accounting: image 540 = baseline 544
− 7 (F1 cleanup-sink) + 3 (F2 IsFound-spill)): **F1** the EFI_ABORTED+FreePool cleanup sinks after
retq only if the hash-MATCH edge is weighted hot (`__builtin_expect`), but that cools the inner loop
so the IVs lose the callee-saved regs; **F2** the image keeps the hot IVs (Index r14, CertHashCount
r13) callee-saved and SPILLS the cold IsFound pointer + rematerialises EFI_ABORTED in rax, which needs
the loop hot. Built + rejected: `__builtin_expect_with_probability` sweep (no p decouples), IV pins
(undershoot −0x16, IsFound won't spill because the match exits the loop), EFS toolkit (slot already
matched, compare direction matched, init-order no-op), failure-edge trio expect(0) (moves F2's spill
but not F1's sink; (A)+trio overrides back). Held patch: work/lane5/iscert-expect-A.patch (the F1 lever
alone, −288 module bytes, below the land bar without the F2 pair). Open lever: a CFG shape that gives
the image both at DEFAULT weights (unidentified). Ledger:
work/lane5/notes/dossiers/SecurityStubDxe-IsCertHashFoundInDbx.ledger.md; [[iscert-plus4-blockplacement]].

### 8. TdxDxeEntryPoint (TdxDxe) — +0x0, 2 div
Size-exact after G254/G258 (TdxDxeEnableTdFeatures returns after reduced-VE / topology-readiness
check as the image; Mmio64Limit r15 pin). Residual = 2 insns (const-hoist / the cold TOPOLOGY_ENUM
handler split). Owner lane6. Ledger: work/lane5/notes/dossiers/TdxDxe-TdxDxeEntryPoint.md;
[[tdxdxeentrypoint-parked]], [[tdxdxeentrypoint-consthoist-residual]].

---

## Landed (G244–G258, 2026-12-25)

Method tags: **dossier** read-only decode, **MIR** `-print-after` pass dump, **IR** irlab emit/cc,
**census** per-site count, **density** orderFrameObjects rule, **cfgdiff** reachability audit.

- **G244** FindBootCsv prints `Info->FileName` (not the struct base), frame 0x58 — *dossier/census* (lane3)
- **G245** Tcg2MeasureGptTable stores TotalSize as the event Size → byte-exact — *decode* (lane2)
- **G246** FindBootCsv too-many-files DEBUG prints `FALLBACK_MAX_DIR_ENTRIES + 1` (25) — *census* (lane3)
- **G247** InstallQemuFwCfgTables reads Type via cursor + advance-before-dispatch → both jump-table
  bases rematerialised, module size-exact — *MIR (MachineLICM)* (lane6)
- **G248** delete PvUefiQueryFallbackEmulation (not in the image's BdsDxe) — *cfgdiff/decode* (lane2/lane1)
- **G249** ParseCsv success-path `Status = EFI_SUCCESS`; CompareCsv zero-init + entry-check order — (lane2)
- **G250** CompareCsv DEBUG_WARN/INFO pass Status / 0 as unused extra varargs (image r8 setup) — *census* (lane3)
- **G251** GetBootInfo byte-exact: carried Status + per-op OpenStatus, null-check combine, decl/zero order;
  behaviour reconstruction (directory-as-loader returns EFI_INVALID_PARAMETER) — *dossier* (lane3)
- **G252** EmulateFallbackShim SysV (drop EFIAPI .c+.h) + explicit `FoundIndex == -1` precondition;
  own-size exact — *convention diagnosis* (lane5)
- **G253** ApplyPcdWindowOverrides pin-free: decl order + field-first UINT16 if-form → image registers +
  16-bit compare; removed G242 pins — *IR (irlab)* (lane2/lane6)
- **G254** TdxDxeEnableTdFeatures returns after reduced-VE; Mmio64Limit r15 pin; TdxDxeEntryPoint
  size-exact — *MIR/decode* (lane6)
- **G255** CompareCsvTargetToBootLoader byte-exact: data-differs DEBUG passes Status, were-same passes
  `(EFI_STATUS)0` (shared DebugPrint); UINT32 FileSize args; LoaderInfo declared+inited last (slot+store
  order); rsi/rdi pins — *MIR (branch-folder) + density* (lane3)
- **G256** PvUefiPkcs7GetSigners size-query path returns without freeing the shared buffer / PERF_END —
  *cfgdiff* (lane2)
- **G257** EmulateFallbackShim BYTE-EXACT: HandleCount declared first (frame slot order, density rule),
  BootInfo fields NULL-inited in descending order, loop bound `HandleCount > Index` — *density + fncmp
  diff* (lane5)
- **G258** TdxDxeEnableTdFeatures topology-readiness check as the image (warns when not ready), Sel
  barriers removed; TdxDxe ndiff 50→4 — *decode* (lane6)

Non-exact trajectory over the batch: ~12 → **8**. EmulateFallbackShim (G257), CompareCsv (G255),
GetBootInfo (G251), Tcg2MeasureGptTable (G245) reached byte-exact; the 8 above remain, each a subtle
source/IR difference with the open lever noted.
