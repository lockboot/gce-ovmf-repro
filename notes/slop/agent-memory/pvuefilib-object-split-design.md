---
name: pvuefilib-object-split-design
description: "PvUefiLib file-split (B46) -- 2nd member .c lands IsConfidential/RequestInPlace/GoneVirtual at end of run; crypt excluded (bitwise-& andb IPA); TdxEnabled=separate lib"
metadata:
  type: project
  modified: 2026-12-24T16:45:00.816Z
---

PvUefiLib structure lead (lane5, for lane1): the "split PvUefiLib into several .c
for placement" hypothesis is the WRONG lever.

Mechanical ground truth (lane2's test): multiple .c in ONE INF archive = ONE
contiguous object run. A new .c in PvUefiLib.inf only REORDERS WITHIN the PvUefiLib
cluster; it can't move a function to a different link position. Verified with
PvUefiTdxEnabled: separate .c -> 0x7892 (end of our cluster); separate LIBRARY ->
0x6d1c (image position). So cross-position placement REQUIRES a separate library
(separate object/archive), seated per-module by the WorkspaceCommon.py override
table (see [[override-table-order-workflow]], [[text-order-is-object-level]]).

Image evidence: PvUefiPei transport block (Write..GetNextVariableName) is contiguous
= the PvUefiLib object; IsConfidential (0x89ceec = SevIsEnabled||TdxEnabled),
RequestInPlace (0x89cf0c = !IsConfidential||GoneVirtual), GoneVirtual (0x89cf2c
xor;ret, called by RequestInPlace) + arg-adapter thunks sit CONTIGUOUS right after
= SAME PvUefiLib object, later in source. In DxeCore -ffunction-sections INTERLEAVES
foreign funcs (ArchUpdateIdtEntry between Read/ReadMagic; InitializeSeparateException
Stacks before Write) -> raw adjacency is a NOISY object-boundary signal in DXE.

TdxEnabled link position VARIES per module: UiApp 0x6d1c early (by DxeAcpiTimerLib),
BdsDxe 0x81c1 in-cluster. That's library link order (override-table domain), NOT
source structure. Forcing it uniformly early overcorrects BdsDxe +64.

IMPLEMENTED (B46): the split IS the right lever for IsConfidential/RequestInPlace/
GoneVirtual -- under one object they sit mid-run (right after WriteMagic), anchored by
PvUefiLib.c's callers; moving them to a 2nd member object PvUefiConfidential.c (listed
AFTER PvUefiLib.c in [Sources]) lands them contiguous at the END of the run in image
order IC, RP, GV, as the image has them. Result: gate 26 non-exact UNCHANGED (0 func
flips -- funcmatch masks rip-disp so it already scored them "exact" when mis-placed),
but -12278 differing bytes (real byte-identity progress: PvUefiPei dbytes 6046->3632 etc).
GoneVirtual keeps noinline (RP's call must stay out-of-line, image 0x89cf19; dropping it
inlines GV into RP -> RP 0.600). RequestInPlace becomes EXTERNAL in the non-crypt TU
(static in crypt) since its callers (lines 486/505) live in PvUefiLib.c.

CRYPT INSTANCE EXCLUDED from the split -- key lever: crypt's CopyFromSharedPages/
FreeSharedPages call IsConfidential via BITWISE-& ( (Size!=0) & PvUefiIsConfidential() ).
Same-TU, clang knows the BOOLEAN return is 0/1 (callee-return-range IPA) and emits plain
"test al"; across a TU split it can't and adds "andb $1,%al" -> regresses those 2 funcs
(SecurityStubDxe 300->298). So crypt keeps IsConfidential+RequestInPlace in PvUefiLib.c
(same TU as the & callers); PvUefiConfidential.c is #ifndef PVUEFI_INSTANCE_CRYPT (empty
for crypt, not listed in PvUefiCryptLib.inf). Non-crypt callers use short-circuit && so no
masking is at risk. LESSON: do NOT split a BOOLEAN helper out of a TU that has bitwise-&
(not &&) callers of it -- the return-range IPA is TU-local. Line-neutral trick: keep the
anchoring #line 267 OUTSIDE any #ifdef branch (a #line in a skipped #else/#ifdef branch is
not processed -> would desync the other instance's __LINE__).

DESIGN: (1) PvUefiLib.c: transport stays; IsConfidential/RequestInPlace/GoneVirtual moved
to PvUefiConfidential.c for non-crypt, kept in-TU for crypt (see above); __LINE__ neutral
(1517 lines, #line 267 at physical 254). (2) PvUefiTdxProbeLib
(lane2, separate library: own INF, class PvUefiTdxProbeLib, FILE_GUID 7C1E3A28, no
ctor, no [Guids], dep of PvUefiLib/PvUefiCryptLib/PvUefiRuntimeLib, DSC-registered) =
PvUefiTdxEnabled + mPvUefiTdxChecked + mPvUefiTdxEnabled ONLY. (3) Per-module seating
of PvUefiTdxProbeLib via override table = lane5 domain. (4) GoneVirtual: non-crypt
reads global (stays in PvUefiLib.c); crypt is constant-0 in its own TU (G145
PvUefiGoneVirtualCrypt.c) for DCE opacity -- see [[gonevirtual-dce-lever]].

Pre-entry xor;ret stub at PvUefiPei 0x89c241 is a DISTINCT constant-0 function (paired
with SEV feature-mask predicate 0x89c244, called from inside the transport), NOT the
GoneVirtual RequestInPlace calls -- lane1's "GoneVirtual near _ModuleEntryPoint"
reading was off.
