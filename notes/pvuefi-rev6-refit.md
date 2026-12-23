# PvUefiLib rev-6 PortIOCall@389 re-fit — 4-move reorder map

Status: PLANNED, deferred to a fresh focused run (per lane1). Baseline: PvUefiLib.c at G85 tip
(8cc4b2c783). Goal: land the __LINE__ anchors below Read@167 by relocating the
`#ifdef PVUEFI_INSTANCE_CRYPT` block (3 moves) + shedding explanatory comments. Authoritative
anchor list: tools/pvuefi-recon.md SOURCE-LINE MAP.

## Current def lines (PvUefiLib.c @ G85) vs target anchors
| function                | current def line | target (DEBUG/ASSERT __LINE__) |
|-------------------------|------------------|--------------------------------|
| PvUefiPortIOCall        | 425 (DEBUG 434)  | DEBUG 389; ASSERT 392, 423, 425 |
| PvUefiCall              | 486              | ASSERT 503, 504, 524; DEBUG 539, 549 |
| PvUefiInitRequest       | 532              | DEBUG 812, 838                 |
| PvUefiGetFirmwareInfo   | 827              | ASSERT 1414, 1418              |
| MakePagesShared         | 879 (#ifdef crypto) | status-check ASSERT 488 (between PortIOCall & Call) |
| MakePagesPrivate        | 903 (#ifdef crypto) | (moves with MakePagesShared)  |
| AllocateSharedPages     | 927 (#ifdef crypto) | shared-page-alloc ASSERT 629, 646, 651 (between Call & InitRequest) |

Also fixed in the map: variable fns (Get/Set/Next/Query/RegisterLocked/SetMode) sit between
InitRequest (838) and Pkcs7GetSigners (1259); `<ASSERT(FALSE)>` 1213; Pkcs7GetSigners 1259/1260.

## Moves (top-down; one commit per landed anchor)
1. Shed ~45 explanatory-comment/blank lines in the Read(167) -> PortIOCall region. Charter rule:
   remove explanatory comments (they are the non-image padding and shift __LINE__); keep only
   image-proven padding. Result: PortIOCall DEBUG 434 -> 389. PortIOCall's internal ASSERT spacing
   (392/423/425 = DEBUG +3/+34/+36) is already correct from rev6b, so landing the DEBUG lands all.
   NOTE: this also shifts Call/InitRequest/etc up 45 (they are re-placed by moves 2-4).
   CHECKPOINT: PortIOCall byte-exact (variants.py / fnmatch); full no-loss compare.
2. Move MakePagesShared + MakePagesPrivate (the #ifdef crypto status-check, ASSERT 488) to BETWEEN
   PortIOCall and Call. Their physical lines push Call to 503-549 (dead in the default instance ->
   Call/PortIOCall adjacent in .text; the ASSERT 488 body appears in the crypto instance, e.g.
   SecurityStubDxe). CHECKPOINT: PvUefiCall byte-exact (503/504/524/539/549).
3. Move AllocateSharedPages + Copy*/Free* (crypto) to BETWEEN Call and InitRequest (ASSERT
   629/646/651). Pushes InitRequest to 812-838. CHECKPOINT: InitRequest byte-exact.
4. Move PvUefiGetFirmwareInfo (827) to the END (target 1414). CHECKPOINT: GetFirmwareInfo byte-exact.

Verify BOTH instances each block: PvUefiPei (default, crypto #ifdef'd out) and a crypto consumer
(SecurityStubDxe, -DPVUEFI_INSTANCE_CRYPT). The crypto-block relocation is behaviour-neutral.

## Key facts / gotchas (carried from this session)
- PERF (G84 1da43a1a67 / G85 8cc4b2c783, both merged): ONLY the two getters (GetVariable,
  GetNextVariableName) have PERF_FUNCTION_BEGIN/END, wrapped `if (!PvUefiGoneVirtual()) {...}`;
  single PERF_FUNCTION_END at a single exit. Set/Query/RegisterLocked/SetMode do NOT.
  PERF_FUNCTION_START_ID 0x30, END_ID 0x31; gate LogPerformanceMeasurementEnabled(PERF_GENERAL_TYPE
  0x40). #include <Library/PerformanceLib.h> + PerformanceLib in the INF; resolves to
  BasePerformanceLibNull (no DSC/Pcd change needed, non-LTO -> the gate+body calls stay real).
  Getters: GetVariable 0.826, GetNextVariableName 0.769.
- Wrap predicate (A): phase-split gone-virtual (DXE reads a flag `movb 0x90b2(%rip)`; PEI is a
  constant-FALSE stub `xorl eax; retq`) = the image's EfiGoneVirtual (UefiRuntimeLib DXE + PEI
  stub). Decision (i): keep PvUefiGoneVirtual. DXE getters already match (it is out-of-line there,
  movb flag). PvUefiPei getters keep a +0.025 residual (PvUefiGoneVirtual inlines in PEI -> cmpb,
  vs image's out-of-line callq). Closing it would need a PEI EfiGoneVirtual/AtRuntime stub lib
  (cross-phase plumbing + AutoGen) for PEI-only gain -> not worth it now. lane1 flagged the
  UefiRuntimeLib dependency as relevant to lane5's AutoGen placeholder re-derivation.
- 504 sizeof ASSERT DOES exist (imm 0x1F8 in PvUefiPei/SecurityStubDxe/PvUefiRuntimeDxe); recon
  line 232's "no 504, drop it" was WRONG (corrected). Keep all three Call ASSERTs 503/504/524.
- No LTO in CLANGDWARF: out-of-line library calls (Null Performance/MemEncrypt) stay as real calls,
  matching the image modulo relocation.
- CRLF file; the Edit tool preserves CRLF. Adding an #include shifts anchors +1 -> compensate by
  removing one blank to keep Write@143/Read@167 (G84 did exactly this).
- G49 struct trick: mRequest is the middle member of a struct { GuardBefore[SIZE_4KB]; Request;
  GuardAfter[SIZE_4KB]; } mRequestBlock + `#define mRequest (mRequestBlock.Request)`, so the 4 KiB
  guards survive -gc-sections. Do not disturb when reordering.
- Charter: NO explanatory comments in reconstruction source (they shift __LINE__); explanations go
  in commit messages / PATCHES.md; code-free lines only as image-proven "(placeholder, ours)".

## Tooling
- variants.py (copied to work/build/tools/): `capture PvUefiPei <Fn> --target-range S-E`, then
  `run PvUefiPei <Fn> <dir>`. Always pass --target-range (fnbyname auto-estimate is unreliable).
- gapaudit.py / autogenshift.py (copied to work/build/tools/): run from work/build so they read
  this workspace's out/.
- no-loss baseline: ../compare-main.txt (81/29/5); the only expected DIFFs are the 4 pre-existing
  non-PvUefiLib rebase regressions (httpDynamicCommand, LinuxInitrdDynamicShellCommand, LogoDxe,
  tftpDynamicCommand).
