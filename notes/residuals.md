# Residual registry — the last non-exact functions

Snapshot (goog-repro tip **60467f5335**, G252): gate **100 IDENTICAL / 4 DIFF / 15 REBASED** of 119
modules, **10 of 1194 functions not byte-exact** across the 4 remaining DIFF modules, **115566**
differing bytes. The from-source .fd differs only in those 4 files. GetBootInfo (G251) and
Tcg2MeasureGptTable (G245) reached byte-exact and are no longer on this list; PvUefiQueryFallbackEmulation
was deleted (G248) as a phantom not present in the image. All numbers below are from `make metrics` /
`make fnmatch` / `tools/clusterdrift.py` on a clean build of this tip.

Per-module differing bytes: BdsDxe 72461, QemuFwCfgAcpiPlatform 18141, SecurityStubDxe 23351, TdxDxe 1613.

A function counts as non-exact when no address-normalized (masked) copy of its instruction sequence
appears anywhere in the target. Every residual here is a **subtle source or IR difference**: the two
builds compute the same thing and call the same helpers, but one small choice upstream of final
instruction selection differs — which value lives in which saved register, whether a constant is held
or rematerialised, how two sibling exits converge, or whether two identical call tails merge. Where a
source change is known to move it, that is listed as an open lever. Where every behaviour-neutral source
form tried produces identical or worse output, that is stated plainly and the untried candidates named.

"own-size Δ" is the function's byte-size minus the target's (clusterdrift slot bracketing); "+0x0" /
"~0" means own-size-exact (body differs, size matches). **BdsDxe's 72461 is almost all cascade:** its
five non-exact functions form one contiguous `.text` cluster whose net own-size is −0x2, and that 2-byte
net shift displaces the whole `.text` tail after the cluster — those displaced bytes, not independent
defects, are the bulk of 72461. The cluster was formerly masked to net 0 by the phantom
PvUefiQueryFallbackEmulation (+0x42, deleted in G248); removing it exposed the true −0x2.

## Summary

| module | function | sim | own-size Δ | residual in one line |
|---|---|---|---|---|
| BdsDxe | ReadFileToNewBuffer | 0.795 | −0x4 | image holds ReadSize in a saved register across the size-check DEBUG calls (+ a return-path copy); ours uses a scratch register |
| BdsDxe | FindBootCsvWithinDirectory | 0.810 | −0xe | image cross-jumps three error exits through one shared bridge block; ours lowers each straight to the epilogue |
| BdsDxe | CompareCsvTargetToBootLoader | 0.796 | +0x10 | image merges the two tail DEBUG calls into one shared call; ours emits both |
| BdsDxe | ParseCsvAndAddBootOption | 0.887 | +0x0 | slot-exact; one residual — the Dump-loop induction updates latch in a different order |
| BdsDxe | EmulateFallbackShim | 0.835 | +0x0 | own-size-exact (SysV + FoundIndex precondition, G252); residual is internal register/order choice |
| QemuFwCfgAcpiPlatform | ApplyPcdWindowOverrides | 0.873 | +0x0 (pin-free −0x1) | the running-max accumulators color to different registers; the UINT16 I/O max compares 16-bit in the image, 32-bit pin-free |
| QemuFwCfgAcpiPlatform | InstallQemuFwCfgTables | 0.456 | ~0 (module size-exact) | large function; cursor-advance structure reconstructed (G247), remaining diff is internal |
| SecurityStubDxe | PvUefiPkcs7GetSigners | 0.722 | ~0 (size-exact) | signedData OID now a .data mOidValue (G243); remaining is internal argument-check/register choice |
| SecurityStubDxe | IsCertHashFoundInDbx | 0.788 | +0x4 | image keeps EFI_ABORTED in a scratch register and rematerialises at the error exit; ours holds it in a saved register |
| TdxDxe | TdxDxeEntryPoint | 0.880 | +0x2 | both hoist the same two values into saved registers across the TdCall chain; they color to swapped registers |

## Per-function detail

### BdsDxe / ReadFileToNewBuffer — 0.795, own-size −0x4
Dossier: notes/dossiers/BdsDxe-ReadFileToNewBuffer.md (+ .ledger.md).
Verified facts: (F1, +1) on the `ReadSize > FALLBACK_MAX_FILE_SIZE` path the `(UINT32)ReadSize` DEBUG arg
is used after two DebugPrintEnabled/LevelEnabled gate calls; the image keeps ReadSize in callee-saved
**r15** (`movl %r15d,…`, REX.B) so it survives those calls, ours keeps it in caller-saved **rdi**
(`movl %edi`). (F2, +3) the image's `Done:` exit carries an extra `movq %rsi,%rbx` copy on the return
path; ours goes rbx→rsi→rax directly.
Levers tried: rdi census — NEGATIVE, rdi is dead across the whole ReadSize region in the image, so there
is no value it carries that ours drops (no G244-style lever); goto-shared-return — no-op;
`__builtin_expect` cold-hint — regressed. Open: a subtle source/IR difference in register class across
the gate calls; no behaviour-neutral source form found to move it. Layout residual.

### BdsDxe / FindBootCsvWithinDirectory — 0.810, own-size −0xe
Decode: notes/findbootcsv-o2-decode.md; review: notes/dossiers/BdsDxe-FindBootCsvWithinDirectory.review.md.
Verified facts: at three consecutive error exits (multiple-dirs c:467, duplicate-csv c:472, open-fail
c:480) the image materialises `EFI_INVALID_PARAMETER` in **rsi** and cross-jumps all three through one
shared bridge `movq %rsi,%rdi; jmp epilogue` (0x165c7); ours materialises it in **rdi** and jumps
straight to the shared epilogue, folding the bridge away. The one exit with distinct source content
(csv-is-dir c:489, with a `Close`) uses rdi in both and matches.
Levers tried: rdi census NEGATIVE (rdi dead in the image there — not a G244 lever); goto-shared-return
no-op (clang constant-propagates and threads back to direct returns); `__builtin_expect` regressed. Open:
a BranchFolder cross-jump the image performs and ours does not; mirror of CompareCsv's merge. Layout.

### BdsDxe / CompareCsvTargetToBootLoader — 0.796, own-size +0x10
Dossier: notes/dossiers/BdsDxe-CompareCsvTargetToBootLoader.md.
Landed: the two uninitialised-local zeroings + entry-check reorder (G249) and the two extra DEBUG
varargs `Status` / `0` (G250, matching the image's r8 setup). Remaining fact (+0x10): the image MERGES
the "size differs" DEBUG_WARN and the "were the same" DEBUG_INFO into one shared `DebugPrint` call
(one predecessor cross-jumps into the other's call); ours emits both calls. lane3 confirmed the
successors already match, so this is BranchFolder tail-merge layout, not a source/arg difference. Open: a
faithful block-layout nudge that triggers the merge; none found. (The +0x10 overshoot currently cancels
the ReadFile/FindBootCsv deficits, so "fixing" it in isolation raises the cluster net — see the header.)

### BdsDxe / ParseCsvAndAddBootOption — 0.887, own-size +0x0 (slot-exact)
Dossier: notes/dossiers/BdsDxe-ParseCsvAndAddBootOption.md (+ §5 ledger).
Landed: success-path `Status = EFI_SUCCESS` (G249) closed the former −0x13. One residual, 0 bytes: the
`Dump:` loop's three induction updates latch in a different order — image `decl %r12d; incl %esi; addq
$0x2,%rbx`, ours `incl %esi; addq $0x2,%rbx; decl %r12d` (r12d = −Index; the `(Index/10)*10 + (−Index)`
modulo test is identical both sides).
Levers tried: four hand-levers (Ptr/Index comma-swap regressed; declare-Index-first no-op; for→while
no-op; explicit −Index local diverged) and a **varbeam beam search** over loopform/stmtswap/declswap/
commute/initassign/moveassign (beam 8, gens 3) — all NEGATIVE, no variant beat baseline. Open: a clang
induction-variable latch scheduling tie-break, not reachable from loop source. Parked.

### BdsDxe / EmulateFallbackShim — 0.835, own-size +0x0 (own-size-exact)
Owner lane5; landed G252. Made SysV (no EFIAPI, .c and .h) with an explicit `FoundIndex == -1`
precondition and the BootInfo declaration first (struct at slot 0x40 as the image); own-size exact and
the caller stays byte-exact. Remaining (rrdiff ~0.938): internal — a subtle source/IR difference in
register/ordering within the body. Open: lane5.

### QemuFwCfgAcpiPlatform / ApplyPcdWindowOverrides — 0.873, own-size +0x0 (pin-free −0x1)
Dossier: notes/dossiers/QemuFwCfgAcpiPlatform-ApplyPcdWindowOverrides.md (+ review).
Verified facts: the four running-max accumulators (loop counter, MaxIoBase, MaxMmio32Base, MaxMmio64Base)
color to different registers than the image; and `MaxIoBase` is UINT16 — the image compares it 16-bit
(`cmpw %cx,%di` + `cmova`, the 0x66 prefix = the +1 byte that makes the function size-exact), while
pin-free clang widens it to a 32-bit `cmpl` with swapped operands (−0x1). The G242 register hints + three
`"+r"` pins currently rebind the accumulators and produce the image's 16-bit compare.
Levers tried: bare register-variable pins without the UINT16-field-first compare REGRESS (the
accumulators are symmetric caller-saved values with no liveness anchor, so forcing an assignment costs
shuffle movs). Open (H1/H2): rewrite the I/O running-max as `if (field16 > MaxIoBase) { MaxIoBase =
field16; IoIndex = …; }` (field-first, both UINT16) so clang emits the image's narrow compare PIN-FREE,
after which the G242 pins should be removable.

### QemuFwCfgAcpiPlatform / InstallQemuFwCfgTables — 0.456, own-size ~0 (module size-exact)
Owner lane6; structure reconstructed in G247 (reads the command Type through the cursor and advances it
before dispatch, as the image; both jump-table bases rematerialised), which took the QemuFwCfg module
size-exact (48000/48000). The largest remaining function (≈1962 insns); the 0.456 is a broad internal
diff. With the module size-exact, QemuFwCfg's 18141 differing bytes are the internal diffs of this
function and ApplyPcd, not displacement. Open: lane6.

### SecurityStubDxe / PvUefiPkcs7GetSigners — 0.722, own-size ~0 (size-exact)
Owner lane5; landed G243 (the Pkcs7 signedData OID is a `.data` mOidValue as in the image), which took
it size-exact. Content census is clean (same calls/DEBUG/constants, 181 = 181 instructions); the whole
residual is one register anchor — the image keeps `TrustedCert` (5th arg) in a saved register for the
body, ours spills it. The arg-check-order/`==SUCCESS` lever that flipped the sibling crypt-library
Pkcs7GetSigners does not apply (no INT_MAX range-check / EFI_ERROR comparison here); an operand reorder
of the two null-checks regressed 0.722→0.713. Open: no behaviour-neutral source handle at this
optimisation level. (PvUefiRuntimeDxe's copy of this function is byte-exact; only the SecurityStubDxe
instance diverges, via its per-instance ABI flags.)

### SecurityStubDxe / IsCertHashFoundInDbx — 0.788, own-size +0x4
Notes: notes/iscert-plus4.md. Verified facts: `Status = EFI_ABORTED` is live across call#0
(X509GetTBSCert), feeding both the NULL-check lea (EFI_INVALID_PARAMETER = base−0x13) and the X509-fail
`return Status`. Ours holds it in callee-saved **r14** across the call; the image keeps it in scratch
**rax** and rematerialises it at the shared error exit — the one extra register-move is the +4.
Levers tried: a `"+r"` pin (sim 0.884→0.946 but module bytes +77 WORSE — "sim up can mean bytes up",
dropped); source-shape goto-Abort (clang folds to IDENTICAL IR, no-op). Open: a subtle source/IR
difference in which register holds the carried status; no faithful lever found. Owner lane6.

### TdxDxe / TdxDxeEntryPoint — 0.880, own-size +0x2 (module size-exact)
Notes: notes/tdxdxeentrypoint-coloring.md. Verified facts: both builds hoist the same two long-lived
values into callee-saved registers across the TdCall chain; they color to swapped registers —
`&SysReturnData` r15(ours)/r14(image), const `0x100000000` r14(ours)/r15(image). Save-set and frame
(0xa8) identical; 58 of 83 differing call-sites are exactly the r14↔r15 mirror swap. (Earlier behaviour
differences landed: reading the TD feature word from the escaped `SysReturnData` struct, and un-hoisting
the X2APIC selector constant.) Open: a subtle source/IR difference in the saved-register assignment; the
whole TdxDxe module residual (1613 bytes) is this one coloring permutation. Owner lane4.

## How we got here — the method, and what it produced (2026-12-25)

The remaining functions were worked with a **dossier → review → ledger** loop: for each function, a
read-only dossier (bounds, frame, full slot table, the verified image facts with addresses); an
independent review by a second lane re-deriving every fact before reading the author's conclusions; then
a hypothesis ledger where no source edit is built without a written prediction. The principle: every
gain came from a **concrete source fact the image encodes and our source did not**, found from image
evidence, not from guessing levers. Findings this produced:

- **G244** — FindBootCsvWithinDirectory prints `Info->FileName` (not the struct base) at the late DEBUGs,
  as the image does. The load-bearing one: it dropped BdsDxe from 75972 to 8619 differing bytes.
- **G245** — Tcg2MeasureGptTable stores the already-computed `TotalSize` as the event `Size` (the image
  CSE's it); byte-exact, and confirmed an F1→F2 causality (the event-buffer spill and the cleanup-block
  placement both resolved from the one source change).
- **G247** — InstallQemuFwCfgTables reads the command Type through the cursor and advances it before
  dispatch (lane6); QemuFwCfg module size-exact.
- **G248–G252** — the BdsDxe FallbackEmulation cluster landing: delete the **phantom
  PvUefiQueryFallbackEmulation** (dead, 0 callers, not in the image's BdsDxe — it was masking the
  cluster's −0x42 deficit at a knife-edge), the held ParseCsv `Status=EFI_SUCCESS` + CompareCsv
  zero-inits/entry-order, CompareCsv's two extra DEBUG varargs, GetBootInfo's **carried-Status** rebuild
  (per-op OpenStatus, image null-check combine, declaration/zero-init order; byte-exact, and a behaviour
  fix — a directory loader path now returns EFI_INVALID_PARAMETER as the image does), and the **SysV**
  EmulateFallbackShim with a FoundIndex precondition.

What remains is ten functions whose residuals are subtle source/IR differences that resisted every
behaviour-neutral source form tried. Four are register-coloring/liveness choices (ReadFile, IsCert,
TdxDxeEntryPoint, ApplyPcd's accumulators); two are BranchFolder decisions in opposite directions
(CompareCsv merges two call tails, FindBootCsv cross-jumps three exit tails); one is a loop-latch
scheduling tie-break (ParseCsv); and three are internal diffs in large or lane-owned functions
(EmulateFallbackShim, InstallQemuFwCfgTables, PvUefiPkcs7GetSigners). Each row above names the concrete
untried lever where one exists — **ApplyPcd's pin-free 16-bit field-first compare is the most promising**
— and states plainly where every form tried was identical or worse. The BdsDxe cluster is 2 bytes
(net −0x2) from a clean sub-tip landing, blocked only by those layout residuals.
