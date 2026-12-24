# Parked residuals: the last-stretch non-exact functions and DIFF modules

Snapshot: tip at generation, gate {IDENTICAL 90, DIFF 18, REBASED 11}; 846184 differing bytes;
**26 of 4975 functions not exact** across the 18 DIFF modules. Data from `make metrics` + per-module
`make fnmatch` (funcmatch EXACT = an address-normalized identical instruction sequence exists in the
target). For whoever picks these up next (incl. a compiler-version sweep).

Classification legend:
- **reg-choice (source/IR, open)** = register colouring / rematerialisation differs (which value lands in which CSR;
  constant rematerialise-vs-pin). The allocator is deterministic and the compiler is the target's own, so the IR
  differs somewhere: a source/IR difference not yet found (parameter types, operand origin, statement shape).
- **stack-colour** = frame size / spill-slot assignment differs (same: an IR difference upstream, e.g. live ranges).
- **LSR/loop** = loop-strength-reduction / idiom lowering (induction-variable form, peel, memset shape).
- **block-order** = basic-block / branch ordering (shrink-wrap, branch-merge, cmov).
- **layout** = byte-exact but for embedded `__LINE__` (DebugAssert/DEBUG) or block placement; fixable by
  net-zero line realignment in source.
- **string/data** = .rodata string-merge order or .data/.bss object spacing/alignment (linker layout).
- **source-open** = behaviour not yet fully reconstructed; a real source change is the lead.

Tools: `irspike.sh <LIB> <OBJ> <FUNC>` (optimized IR + pre-greedy MIR + disasm); `funcmatch.py`
(per-fn similarity); `gapwalk.py` (inter-function gap/stub/padding); `funcorder.py` (link order);
`calltargets.py` (hidden call-target id mismatches); HLIL exports under `hlil/` for source-open leads.

NOTE: reg-choice (source/IR, open)/stack-colour/LSR/block-order/string/data residuals are deferred to the compiler-version
pass per the user (same clang snapshot already gives 90 byte-exact modules; these are its deterministic
choices on IR that differs subtly or is identical). The genuinely actionable source-open leads are the
BdsDxe FallbackEmulationLib/CSV set, GSetup AddBootOption, and parts of QemuFwCfgAcpiPlatform.

## 18 DIFF modules (bytes, fn-exact, dominant residual)

| module | diff bytes | fn-exact | dominant residual |
|---|---|---|---|
| AmdSevDxe | 19102 | 162/162 | string/data + PvUefi lib (fn-exact) |
| BdsDxe | 128342 | 574/583 | source-open: FallbackEmulationLib CSV set (9 fns) |
| DxeCore | 147906 | 658/659 | CoreLoadPeImage (source/HLIL) + PvUefi |
| GSetup | 6781 | 107/107 | string: AddBootOption str2.2 fragment order |
| IoMmuDxe | 14657 | 173/174 | SetMemorySharedOrPrivate (reg-choice (source/IR, open)) |
| LegacyBiosDxe | 4903 | 203/203 | layout/__LINE__ (fn-exact) |
| PlatformDxe | 20718 | 178/178 | string/data + PvUefi (fn-exact) |
| PlatformPei | 38178 | 363/364 | SetMemorySharedOrPrivate (reg-choice (source/IR, open)) + data |
| PvUefiPei | 17815 | 110/110 | PvUefi .bss/data layout (fn-exact) |
| PvUefiRuntimeDxe | 16077 | 143/144 | PvUefiRuntimeRegister + .bss order |
| QemuFwCfgAcpiPlatform | 21076 | 178/180 | InstallQemuFwCfgTables + ApplyPcdWindowOverrides |
| SecMain | 12207 | 248/249 | SecMapApicBaseUnencrypted (SEC) + data |
| SecurityStubDxe | 81827 | 300/305 | 5 fns (reg-choice (source/IR, open) + crypt + Tcg2Measure*) |
| Tcg2Dxe | 85660 | 369/370 | ShouldProcessHashExtendEvent + PvUefi + layout |
| Tcg2Pei | 73619 | 324/326 | BuildNonHostInfo + ShouldProcessHashExtendEvent |
| TdTcg2Dxe | 0 | 178/178 | RESOLVED: IDENTICAL via G163 (one DEBUG string moved the content-sorted pool; the jump-table reading was wrong) |
| TdxDxe | 14141 | 123/125 | TdxDxeEntryPoint (stack-colour) + SetMemorySharedOrPrivate |
| UiApp | 141016 | 558/558 | .text->.rodata alignment + GUID/Protocol spacing (fn-exact) |

## The 26 non-exact functions

Grouped by unique function (several are one library function linked into multiple modules). The
strict count of 26 is the gate metric (funcmatch EXACT = an address-normalized identical sequence
exists ANYWHERE in the target). The PvUefi* entries below (Call/PortIOCall/GetVariable/
GetFirmwareInfo) are ADDITIONAL per-position residuals tracked by lane5: they funcmatch-EXACT
because an identical copy matches elsewhere, but differ at their correct link position -- included
here because they are real reconstruction residuals even though they are not in the gate's 26.

### reg-choice (source/IR, open) / stack-colour (parked for compiler-version pass)
- **SetMemorySharedOrPrivate** (~0.805) in IoMmuDxe, PlatformPei, SecurityStubDxe, TdxDxe -- one
  BaseMemEncryptTdxLib fn in 4 copies. 477 insns, frame 0x118, 8-CSR push all match; residual =
  args park to different CSRs (image Mode->esi/Cr3->rdi; ours Mode->edi/Cr3->rbx) + uniform +8 slot.
  Tried: HLIL->C close; varsearch; irspike IR/MIR; alloca/decl reorder = byte-identical (no lever).
  Classification regalloc. Tool irspike.sh. Note work/build/notes/g82-regalloc-method-spike.md.
- **Tcg2MeasurePeImage** (0.399) + **Tcg2MeasureGptTable** (0.482) in SecurityStubDxe. Image frame
  0x48 vs ours 0x38; image pins EFI_UNSUPPORTED in CSR r12 (-> spills ImageAddress+ImageSize), ours
  rematerialises it (keeps ImageAddress in rbx, 1 spill). Same 8-CSR set, same +6 EFI_OUT_OF_RESOURCES
  trick. Tried: `return Status;` liveness lever = no-op (constant-folds). Classification reg-choice (source/IR, open)/
  stack-colour. Tool irspike. Note work/build/notes/tcg2measurepeimage-frame.md, work/lane3/notes/
  tcg2measure-gpt-decode.md.
- **TdxDxeEntryPoint** (0.855) in TdxDxe. G150/G154/G155 landed (VM_WR TdCallGce arg placement
  corrected by lane4; frame now 0xa8, 3 buffers on 0x78/0x48/0x88; d-ins 49->35). Residual = r14/r15
  regalloc. Classification stack-colour/regalloc. Note work/lane3/notes/tdxdxe-byte.md; lane4 G155.
- **PvUefiCall** (reg-choice (source/IR, open)) + **PvUefiPortIOCall**, **PvUefiGetVariable**, **PvUefiGetFirmwareInfo**
  (code-diff) in Tcg2Pei/Tcg2Dxe/others -- lane5 PvUefiLib. PortIOCall: image holds Size in a 4th
  CSR (r12/r14) + re-leas &mRequest per loop; ours hoists (3 CSR). GetVariable: image 3 separate
  test;je + shrink-wraps first; ours merges to sete/or, no shrink-wrap. Tried (lane5): inline-base,
  pointer-walk, linkage changes -- all WORSE or no-op (clang CSEs at -Oz). Classification reg-choice (source/IR, open)/
  block-order. Note work/lane5/notes/pvuefi-residue-parked.md.
- **PvUefiRuntimeRegister** (0.863) in PvUefiRuntimeDxe -- lane5. Residual tied to the PvUefiRuntime
  .bss absolute layout (image packs mixed-size globals contiguous; our -fdata-sections groups by
  alignment). Tried: externalise, struct, -fno-data-sections -- all regress other fns. Classification
  data (build-config). Note work/lane5/notes/pvuefi-residue-parked.md, pvuefi-variable-fns.md.

### LSR / block-order (parked for compiler-version pass)
- **BuildNonHostInfo** (0.825) in Tcg2Pei. The compound-literal zero of Reserved[15]: image emits a
  peeled byte + 14-iter byte loop; ours two overlapping `andq $0`. Tried 17 source forms (plain/
  volatile/peel/IV-type/head-overlay) -- all fold the base into the IV; LSR won't produce the image's
  base-displacement loop. Classification LSR/loop. Tool: bnhi.c compile harness (out/spike).
- **ShouldProcessHashExtendEvent** (0.862) in Tcg2Dxe + Tcg2Pei (twins). Branch-order; zero line
  slack. Classification block-order (clang-version/gate). Note work/lane3/notes/tcg2pei-nonexact-triage.md.
- **IsCertHashFoundInDbx** (0.788) in SecurityStubDxe. Block/branch codegen. Note work/lane4/notes/
  verify-sweep.md, work/lane3/notes/relink-plan.md.
- **PvUefiPkcs7GetSigners** (0.775) in SecurityStubDxe -- crypt wrapper; lane5 G142 area. Codegen.
- **SecMapApicBaseUnencrypted** (0.615) in SecMain -- SEC-phase (XIP, image VA 0xfffdbaad). Codegen/
  layout. Note work/lane5/notes/secmain-triage.md.

### source-open (actionable -- real source leads)
- **BdsDxe FallbackEmulationLib / CSV boot set (9 fns)**: GetFileInfo (0.797), ReadFileToNewBuffer
  (0.789), FindBootCsvWithinDirectory (0.673), FindBootCsvDirectory (0.874), GetBootInfo (0.634),
  CompareCsvTargetToBootLoader (0.734), ParseCsvAndAddBootOption (0.875), ProcessCsv (0.701),
  EmulateFallbackShim (0.783). Behaviour DECODED from BdsDxe HLIL: helper identity map, BootInfo
  5xUINT64 struct, exact UTF-16 string pool, CRLF strip, StrCaseCmp single-unsigned-subtract form.
  Lead: implement per the HLIL (helper arg order, struct field order, string literals). Highest-yield
  open work. Owner lane3. Note work/lane3/notes/fallback-emulation-hlil.md, fallback-helper-argorder.md.
- **CoreLoadPeImage** (0.672) in DxeCore. Source/HLIL lead. Note work/lane3/notes/tcg2-dxecore-hlil-
  findings.md, peicore-loadimage-debug-decode.md.
- **InstallQemuFwCfgTables** (0.564, 1928 insns) in QemuFwCfgAcpiPlatform -- large; structure/source.
  **ApplyPcdWindowOverrides** (0.800) -- G152 partial (MMIO64 guard if-else). Note work/lane3/notes/
  qemufwcfg-g19-structure.md, work/lane4/notes/qemufwcfg-g19-*.md.

## Function-exact DIFF modules (residual is data/layout only)

- **GSetup** (6781): .rodata wide-string merge order; ONLY the two AddBootOption "boot specifier"
  literals are at image pos 5-6 vs ours 16-17. Not link-order (lld merges identically; object order
  matches) and all 3 string refs are in one function/object. Lead (source-open): restructure
  AddBootOption.c (UefiBootManagerLib/G24) so the boot-specifier print is a separate helper / earlier
  source position -> clang emits those literals into an earlier str2.2 fragment. Note work/build/notes/
  gsetup-string-order.md.
- **UiApp** (-64, ndiff shift): .text->.rodata boundary alignment (image pads 12 cc bytes to align
  mHexStr to 0x25600 / 256; ours 16-aligned at 0x255f0) + GUID/Protocol/PCD inter-object gaps (~+42).
  NOT the SPrintMarker table (identical 59 entries). Confirmed (lane3) not a per-module BasePrintLib/
  PCD effect; linker layout, source/INF handle not yet found. PvUefiTdxEnabled placement was fixed (separate
  early-object lands it at image 0x6d1c, no regression) but is NOT the -64. Note work/build/notes/
  uiapp-minus64-gapwalk.md.
- **TdTcg2Dxe** (2159, strong partial): SPrintMarker format jump table ours 8 / image 5 entries
  (+ GUID data spacing). Refuted: same BasePrintLib instance (both have mHexStr), same DSC mapping ->
  pure codegen (SPrintMarker inlined/specialized by caller context in the image). Parked. Note
  work/lane3/notes/tdtcg2dxe-missing-timerlib.md.
- **LegacyBiosDxe** (4903): layout / embedded __LINE__ (G37 line pass). Note work/lane4/notes/
  legacybios-g37-lines.md.
- **AmdSevDxe** (19102), **PlatformDxe** (20718), **PvUefiPei** (17815): function-exact; residual is
  PvUefiLib function/object placement + .bss/.data spacing. Folds into lane5's PvUefiLib multi-object
  structure design (TdxEnabled/GoneVirtual/IsConfidential/RequestInPlace split across .c, per-module
  object order). Note work/lane5/notes/pvuefi-residue-parked.md, autogen-restructure-lane5.md.

## Cross-cutting / library-shared residuals

- **PvUefiLib object structure** (lane5 leads): the image splits PvUefiLib into several .c (objects).
  PvUefiTdxEnabled is extracted to its own object (committed B50 0f77a5be7c = PvUefiTdxProbeLib,
  {PvUefiTdxEnabled + 2 caches} only). Per lane5: GoneVirtual stays INSIDE the PvUefiLib cluster
  (RequestInPlace calls it contiguous with the transport), NOT folded with TdxEnabled; the pre-entry
  xor;ret stub (e.g. PvUefiPei 0x89c241) is a DISTINCT constant-0 fn, not GoneVirtual. Placement is
  per-module (UiApp TdxEnabled early 0x6d1c, BdsDxe in-cluster 0x81c1) -> handled by lane5's
  per-module WorkspaceCommon.py override-table seating on top of B50. The separate object relocates
  without regressing the 90 IDENTICAL.
- **Library link order** (B14/B16/B18 override table, WorkspaceCommon.py): several modules became
  IDENTICAL via TdxLib slot-1 reseat; new dependencies perturb the sort -- gate on full compare.
- **SPrintMarker jump table** (BasePrintLib): 8-vs-5 entries in TdTcg2Dxe/GSetup residuals; pure
  codegen (caller-context specialization), same lib instance. Compiler-version-pass candidate.
