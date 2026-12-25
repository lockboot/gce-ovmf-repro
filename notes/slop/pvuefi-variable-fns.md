# PvUefi variable-function residuals (PvUefiRuntimeDxe +217 / PvUefiPei +416) -- lane1-coord assignment

Tip ae27dc61e1. gapaudit top gaps (all PvUefiLib/PvUefiRuntimeLib functions, lane2's area, now unowned):
  PvUefiQueryVariableInfo  +85  (t-only 85, b-only 0 -- our version a strict subset)
  PvUefiGetVariable        +113 (PvUefiPei)  -- already has PERF (G84); gap is logic/PEI instance
  PvUefiSetMode            +43
  PvUefiSetVariable        +28
  PvUefiGetNextVariableName ~+1

## MEANING difference (confirmed, not reg-alloc): PERF instrumentation + fuller function logic
The image instruments the variable functions with PERF_FUNCTION_BEGIN/END, GUARDED the way lane2 did in
G84/G85 (GetVariable/GetNextVariableName):
    if (!PvUefiGoneVirtual ()) { PERF_FUNCTION_BEGIN (); }  ... body ...
    if (!PvUefiGoneVirtual ()) { PERF_FUNCTION_END (); }
Each guarded PERF macro compiles to: call PvUefiGoneVirtual; test;jne skip; call LogPerformanceMeasurementEnabled;
test;je skip; lea gEfiCallerIdGuid,rcx; lea __func__,r8; call LogPerformanceMeasurement; skip:. That is the
repeated `if(!A()&&B()) Log(&Guid,func)` pattern seen ~4-5x in the target QueryVariableInfo (0x752c=gEfiCallerIdGuid,
0x6373="PvUefiQueryVariableInfo"; our map: LogPerformanceMeasurement 0x418f, ...Enabled 0x4192, gEfiCallerIdGuid 0x7100).
QueryVariableInfo/SetVariable/SetMode LACK these macros; the image has them.

QUANTIFIED (experiment: added guarded PERF_FUNCTION_BEGIN/END to QueryVariableInfo, built, reverted):
  QueryVariableInfo +85 -> +57. So ~28 insns = the PERF pair; the remaining ~57 = FULLER LOGIC the image's
  version has and our stub lacks (our QueryVariableInfo is a 23-line single-return stub; the image has multiple
  return/error paths -- hence multiple PERF_FUNCTION_END sites -- plus validation/result handling).

## SCOPE / RECOMMENDATION
Not a quick timeboxed win. It's a sizeable, per-function reconstruction across ~5 variable functions: add the
guarded PERF macros (pattern-based, easy, ~1/3 of each gap) AND reconstruct each function's full logic
(validation, error returns, result handling -- ~2/3, needs decoding each target function). This is the natural
continuation of lane2's G84/G85 PERF work plus the variable-handling logic, now unowned (lane2 on security).
Recommend a dedicated focused effort (one function at a time: decode target -> rewrite -> variants byte-check ->
re-pad __LINE__). Reported to lane1-coord; can take it on if assigned. No partial commit (PERF-only wouldn't
flip a module -- the logic gap remains).
