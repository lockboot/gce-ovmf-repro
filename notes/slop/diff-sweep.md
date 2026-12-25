# DIFF-module flip sweep (read-only)

Tip: `d9225ffcf2`. Baseline `work/compare-main.txt` = 84 IDENTICAL / 26 DIFF / 5 REBASED.
Method: `make compare` (first-diff region), `gapaudit.py` (own/closure net), `fnmatch` (per-function
exactness). "own" = module .lib functions (AutoGen excluded). "closure" = libraries + AutoGen + gaps.
Net sign: `t_only - b_only`; **positive = target has more (we under-emit); negative = we over-emit.**

## Blocker legend
- **WALL** = library `.text` ordering (functions byte-exact but placed differently). Not solvable
  per-module; the documented BaseTools no-constructor sort tiebreak. A module is WALL-capped when
  `make fnmatch` shows (near-)all functions exact yet the module is DIFF.
- **PVUEFI** = missing/!= PvUefiLib code in the closure (lane5 owns PvUefiLib.c). Shows as closure
  net >> 0 with the top gap a `PvUefi*` function and built size < target.
- **AUTOGEN** = AutoGen.c line count / constructor list (ProcessLibraryConstructorList assert shift).
- **OWN** = the module's own `.c` differs (fixable here).
- **MEMENC** = BaseMemEncryptSevLib regalloc (SetMemoryEncDec / SetMemorySharedOrPrivate), a shared
  lib; register allocation, not a meaning diff.

## Per-module (26)

| Module | ownNet | closNet | first | fnmatch | primary blocker (ordered) |
|---|---|---|---|---|---|
| ConPlatformDxe | 0 | 0 | 0x9c hdr | 163/163 exact | **WALL** only (pure reorder; built +64) |
| DriverHealthManagerDxe | 0 | 0 | 0xa8 hdr | 180/180 exact | **WALL** only (pure reorder) |
| Shell | 0 | 0 | 0x240 .text | 1673/1673 exact | **WALL** only (ndiff 6885/933k = 0.7%, small reorder) |
| GSetup | 0 | 0 | 0xa8 hdr | 94/113 anchored, own exact | **WALL** only (G20: all 15 app fns byte-exact) |
| LegacyBiosDxe | 0 | 0 | 0x283 .text | all fns exact | **WALL** only (G37: every fn exact; rel32 cascade) |
| TdTcg2Dxe | 0 | 0 | 0xa8 hdr | all own exact | **WALL** + code-free +6 __LINE__ in InstallAcpiTable/DriverEntry (parked) |
| FvbServicesRuntimeDxe | 0 | 0 | 0x217a .text | 209/210 | **WALL** + MEMENC (SetMemoryEncDec 0.886) |
| IoMmuDxe | 0 | +6 | 0xa8 hdr | 190/193 | **WALL** + MEMENC (SetMemoryEncDec/SharedOrPrivate) + mHexStr data |
| SecMain | 0 (17/17) | 0 | 0x9c hdr | 280/282 | **WALL** + OWN regalloc (SevEsProtocolFailure 0.842, SecMapApicBaseUnencrypted 0.615) |
| PeiCore | +1 | 0 | 0xb0 hdr | 309/311 | **WALL** + OWN +1 (parked on library order) |
| AmdSevDxe | -3 | +375 | 0x9c hdr | 104/161 | **PVUEFI** (PvUefiLogBootInfo+32 etc.) + own (3,0) thunk (parked) |
| BdsDxe | 0 | +473 | 0x9c hdr | 475/587 | **PVUEFI** (PvUefiLogBootInfo+34) |
| PlatformDxe | 0 | +323 | 0x9c hdr | 136/179 | **PVUEFI** (PvUefiCall+21) |
| PvUefiPei | 0 | +416 | 0x9d hdr | 67/102 | **PVUEFI** (PvUefiGetVariable+113) |
| SecurityStubDxe | 0 | +346 | 0x9c hdr | 236/332 | **PVUEFI** (PvUefiPkcs7GetSigners+40, crypt lib) |
| Tcg2Dxe | 0 | +290 | 0x9c hdr | 317/398 | **PVUEFI** (PvUefiGetFirmwareInfo 271 insns; chars done, lane5) |
| UiApp | 0 | +365 | 0x9c hdr | 489/562 | **PVUEFI** (PvUefiLogBootInfo+28) |
| DxeCore | +3 | +345 | 0x9d hdr | 725/738 | **PVUEFI** (PvUefiLogModuleLoadEvent+28) + OWN +3 |
| PlatformPei | +7 | +273 | 0x9c hdr | 267/369 | **PVUEFI** + PlatformInitLib (lane2) + OWN +7 (IntelTdxInitialize done; residue regalloc) |
| Tcg2Pei | -30 | +388 | 0x9c hdr | 329/350 | **PVUEFI** (PvUefiCall+21) + **OWN -30** (we over-emit 30 own insns) |
| Tcg2PlatformPei | 0 | +60 | 0x9c hdr | 188/191 | library closure (+60) |
| TpmMmioSevDecryptPei | 0 | +59 | 0x9d hdr | 127/131 | library closure (+59; AsmWriteCr0 regalloc) |
| Tcg2ConfigPei | 0 | +23 | 0x9c hdr | 140/145 | library closure (+23) |
| PvUefiRuntimeDxe | -18 | +88 | 0xe80 hdr | 144/163 | **OWN -18** (GooglePkg module own code) + PvUefiLib |
| QemuFwCfgAcpiPlatform | -16 | 0 | 0x9c hdr | 201/209 | **OWN -16** block placement (InstallQemuFwCfgTables 0.564) + AUTOGEN |
| TdxDxe | +6 | +6 | 0x9c hdr | 145/148 | **OWN +6** regalloc (TdxDxeEntryPoint 794 insns) + MEMENC + mHexStr |

## Ranking: could flip WITHOUT crossing the library-order wall

These are DIFF for a reason that is NOT the function-placement wall, so targeted work (mine, lane5, or
AutoGen) can flip them. Highest ROI first.

1. **QemuFwCfgAcpiPlatform** (own -16, closure 0, no PvUefi gap). Blocker is own block placement +
   AutoGen only; no WALL symptom (its library closure is net 0). Task 2 target. Best own-code ROI.
2. **Tcg2PlatformPei / Tcg2ConfigPei / TpmMmioSevDecryptPei** (closure +60/+23/+59, own 0, small).
   No own diff, no PvUefi-dominant gap; the closure is ordinary library code/count. If the gap is a
   library instance/AutoGen difference (not the ordering wall), these are small and could flip. Verify
   each closure gap's source (next tier of effort).
3. **The PvUefiLib group** — flip when lane5 finishes PvUefiLib.c, *provided* they are not also
   WALL-capped underneath: BdsDxe, PlatformDxe, PvUefiPei, SecurityStubDxe, Tcg2Dxe, UiApp, AmdSevDxe,
   DxeCore (+own 3), PlatformPei (+lane2 PlatformInitLib, +own 7). Own code is already ~0 for most, so
   these are gated on lane5, not on me. **Flag:** cannot confirm wall-free until the PvUefi code is in;
   re-run fnmatch after lane5 lands PvUefiLib to see if a reorder remains.
4. **Own-code-heavy, mine to try:** Tcg2Pei (own -30, also PvUefi), PvUefiRuntimeDxe (own -18).
   Real own-code deltas; worth decoding like AmdSevDxe. But both also carry PvUefi closure, so a flip
   needs lane5 too.
5. **Regalloc-capped (low ROI, lever-only):** TdxDxe (TdxDxeEntryPoint 794-insn register scheduling),
   SecMain (SevEsProtocolFailure/SecMapApicBaseUnencrypted regalloc). Meaning matches; only register
   allocation differs. Park unless a lever appears.

## Truly capped by the library-order wall (no code work flips them)

All functions byte-exact (or all but a shared-lib regalloc), DIFF only from function placement:
**ConPlatformDxe, DriverHealthManagerDxe, Shell, GSetup, LegacyBiosDxe, TdTcg2Dxe**, and effectively
**PeiCore, SecMain, FvbServicesRuntimeDxe, IoMmuDxe** (one or two shared-lib/own regalloc functions on
top of the reorder). These need the ordering wall solved; nothing else blocks them. Shell is notable:
0.7% ndiff, all 1673 functions exact, so its reorder is small — if any module exposes a crack in the
wall cheaply, Shell is the one to study.

## Summary for effort allocation
- **Mine, non-wall, actionable now:** QemuFwCfgAcpiPlatform (task 2), then the three small-closure PEIs.
- **Gated on lane5 (PvUefiLib):** 9 modules; biggest single lever in the whole set (PvUefi* closure
  appears in AmdSevDxe/BdsDxe/DxeCore/PlatformDxe/PlatformPei/PvUefiPei/SecurityStubDxe/Tcg2Dxe/UiApp).
- **Wall-capped:** ~10 modules; blocked until the BaseTools link-order wall is solved.
