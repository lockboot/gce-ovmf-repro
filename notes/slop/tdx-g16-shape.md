# TdxDxe (G16) + TdTcg2Dxe byte-gap shape analysis

Done at goog-repro tip f6f8598a55. Conclusion: NO missing functional/trust code in
either module. The .text size gaps (TdxDxe -832 B, TdTcg2Dxe -1600 B) are register
allocation + inlining/scheduling + upstream library/data-version differences - the
same class parked for GSetup / LegacyBiosInt86. Both are functionally equivalent.

## Method note (important - first pass was WRONG)
The masked per-function diff with a GROWING window (built_insns * 1.3) over-extends
past a function's end into the next function and into data-in-.text, which inflates
"target-only" counts and fabricates a "missing code everywhere" signal. ALWAYS bound
the target function by its true [addr, next_addr) from lane3's HLIL
(work/lane3/hlil/TdxDxe.txt, TdTcg2Dxe.txt); HLIL VA base is 0x400000, target .efi
disasm base is 0, so target_offset = HLIL_addr - 0x400000. fnmatch's substring match
and any HLIL-bounds span are both confounded by string/format tables embedded in
.text (e.g. BasePrintLib), which disassemble as junk instructions - don't trust a big
"uncovered span" without checking it's code (look for an early retq then garbage).

## TdxDxe per-function (true bounds)
- SetMemorySharedOrPrivate: built 477 / target 476, ratio 0.907 - regalloc only.
  The TDX page-conversion trust primitive is COMPLETE. MapGPA retry loop
  (TDVMCALL_STATUS_RETRY, MAX_RETRIES_PER_PAGE) + TdAcceptPages on shared->private
  are present in BaseMemEncryptTdxLib/MemoryEncryption.c:567-583 (SetOrClearSharedBit
  helper, itself byte-EXACT). BaseMemEncryptTdxLib is a SHARED lib (integrator sign-off).
- FreePages: built 51 / target 51 - regalloc.
- TdxDxeEntryPoint: built 763 / target 800 (+37). The one block flagged "target-only"
  [f(4, base, base+0x400, 0, 0) then a bool call] is TdCall(TDCALL_TDREPORT=4, TdReport,
  TdReport+TD_REPORT_SIZE=0x400, 0, NULL) from TdxDxeRequestTdQuote (TdxDxe.c:394),
  which our build INLINES into the entry point exactly as the target does (HLIL
  sub_40467e; DEBUG strings all match: "Failed to get TD report", "TD report
  successfully generated", "Attempting to get TD quote from VMM", "RequestTdQuote call
  completed successfully"). PRESENT, not missing - alignment just broke on regalloc.
  The +37 is error-check/debug-report wrapping, fuller struct zero-init, and
  helper-calls-vs-direct-stores.
- mHexStr 0.15 = data symbol (hex table), funcmatch artifact.

## TdTcg2Dxe per-function (true bounds)
- TcgCommLogEvent 154/142 (0.959), InstallAcpiTable 91/91 (0.989), DriverEntry
  144/144 (0.972) - all ~same size, regalloc only. CC event-log path (TcgCommLogEvent)
  has no missing code.
- ProcessLibraryConstructorList 0.858 = AutoGen library-constructor graph (lane5 class).
- _gPcd_FixedAtBuild_PcdTcgLogAreaMinLen, gEfiHobListGuid, gEfiCcMeasurementProtocolGuid
  = PCD/GUID data symbols, funcmatch artifacts.

## Disposition
Both modules: park the register-allocation residue; treat as functionally equivalent.
No source change made (nothing to fix). If byte-exactness is ever revisited, it's the
regalloc + library-snapshot grind, not reconstruction.
