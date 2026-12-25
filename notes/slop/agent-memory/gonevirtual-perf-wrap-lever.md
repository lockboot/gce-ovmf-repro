---
name: gonevirtual-perf-wrap-lever
description: GCE PvUefiLib telemetry PERF is wrapped in if(!PvUefiGoneVirtual()); verify PERF guard form via disasm not HLIL
metadata:
  type: project
  modified: 2026-12-24T13:03:36.657Z
---

In the GCE image, PvUefiLib functions guard PERF_FUNCTION_BEGIN/END with `if (!PvUefiGoneVirtual ()) { ... }` (the variable functions AND the telemetry LogBootInfo/LogModuleLoadEvent). Our LogBootInfo/LogModuleLoadEvent originally called PERF_FUNCTION_BEGIN/END UNGUARDED -> an extra pair of `callq; testb; jne` vs the image, stuck at ratio ~0.89 regardless of __LINE__. Adding the wrap + realigning __LINE__ made LogBootInfo byte-exact in BdsDxe+UiApp and LogModuleLoadEvent in DxeCore (commit 01f2d264f7, 218->213).

Key lessons:
- If a function's funcmatch ratio does NOT change when you align its DEBUG/ASSERT __LINE__, the blocker is CODE, not layout. Stop padding and diff the instructions.
- Verify the PERF guard FORM from DISASSEMBLY, not HLIL: HLIL silently drops the enabled() argument, so `LogPerformanceMeasurementEnabled(0x40)` (PERF_FUNCTION_*) can look like no-arg `PerformanceMeasurementEnabled()` (PERF_START/CODE). Both the image and our build link BasePerformanceLibNull (PerformanceMeasurementEnabled = return 0) and both use the arg form; the DSC PerformanceLib-instance theory was a dead end. See [[decode-tooling-caveats]].
- PERF_FUNCTION_START_ID=0x30, END_ID=0x31 (the `movl $0x30/$0x31,0x20(%rsp)` stores). The macro bodies differ only by the guard fn: PERF_FUNCTION_* use LogPerformanceMeasurementEnabled(PERF_GENERAL_TYPE=0x40); PERF_START/END/CODE use PerformanceMeasurementEnabled().
- float.py (session scratch) reassembles PvUefiLib.c lines 898->EOF in image order with tunable blank knobs + a wrap_perf() transform; re-derive if scratch is cleared. The lower half is now in image order (LogModuleLoadEvent above crypt, crypt -38, LogBootInfo/InitFirmwareInfo/GetFirmwareInfo after). Relates to [[pvuefilib-linecount-shifts-all-consumers]], [[oz-inlining-linkage-lever]].

CRYPT instance confirmed (G136, SecurityStubDxe): the wrap's outer gate is PvUefiGoneVirtual() compiled OUT-OF-LINE to a constant-FALSE stub `xorl eax;ret` at 0x75c2, with 9 call sites = every PERF-wrapped crypt function (AllocateSharedPages, Authenticode, Pkcs7, X509, etc.). Our crypt X509/Authenticode/Pkcs7 had BARE PERF. Wrapping bare PvUefiX509GetTbsCert flipped it BYTE-EXACT (0.893->exact), gate unchanged {90,18,11}. X509 embeds no __LINE__ and the `#line 1309` directive downstream absorbs the +7 physical lines, so no consumer __LINE__ shifts -- no net-zero padding needed when the edit sits above a #line directive with no __LINE__-bearing code between.

- The wrap is NECESSARY but not SUFFICIENT for Authenticode/Pkcs7 (G137). Both call 0x75c2 (Authenticode image 0x701e/0x7127, Pkcs7 0x7190/0x7415) so the wrap is verified image structure -- LAND it even if it doesn't flip, as long as the exact-set holds (lane1 directive). Judge by BYTES, not funcmatch ratio: a structurally-correct wrap LOWERS the ratio (Authenticode 0.890->0.800) because the 0.890 was a false high (body matched, required gate missing).
- Pkcs7 __LINE__ compensation that WORKED: its 3 ASSERT immediates (0x4bd/0x4eb/0x4ec=1213/1259/1260, byte-identical to the image) were held by a bare `#line 1201` directive placed right AFTER the begin-wrap and BEFORE the DEBUG line (pin the line the asserts are measured from; distance to each assert is preserved since nothing between is edited). Absolute => immune to the lines Authenticode's wrap adds above; sits inside the crypt #if so non-crypt consumers stay governed by the downstream #line 1309; no "restore" directive needed because #line 1309 recalibrates below and nothing __LINE__-bearing sits between. Pkcs7 0.682->0.688 (was 0.672 WITHOUT the pin). Authenticode has no asserts so needs no pin.
- Authenticode residual after the wrap = regalloc around the 7-param gate; varsearch with the wrap as baseline found NO bytes-exact single/pair (best splitvar.CertSize UINT32 d-ins 6 -- a narrowing HYPOTHESIS, not applied: not self-justifying without a bytes hit).

Still non-exact: GetFirmwareInfo (Tcg2Dxe) -- image InitFirmwareInfo uses `if (Status != EFI_SUCCESS)` not `if (EFI_ERROR(Status))`, plus a +4 __LINE__ tail-spacing gap.
