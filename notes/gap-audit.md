# Gap audit of the "functional" modules (2026-12-23)

Question: does any module marked `functional` in `notes/module-status.txt` have target code our source
does not produce (as TdxDxe/TdTcg2Dxe seemed to), rather than differing only by layout, `__LINE__`,
register allocation or library closure?

Tool: `python3 -I tools/gapaudit.py --status functional` (per-module detail in `out/gapaudit/<Module>.txt`,
summary in `out/gapaudit/summary.txt`). Built side is `out/clang-llvmorg-24-init-211-g4584a648-1/` as
rebuilt at 13:47. Instructions are masked to mnemonic + registers. Columns:

- **ms**: order-free multiset of masked instructions, target-only / built-only / net. Does not depend
  on pairing; the primary signal.
- **own**: target-only / built-only in the module's own `.lib` functions (AutoGen excluded), after
  pairing each non-exact built function with a target function. Target functions are cut at call
  targets, lea-taken and data-stored code pointers, and the edges of exact anchors.
- **closure**: net of library functions, AutoGen and target functions no built function pairs with
  ("unattributed"). These are labelled by the ASSERT `__FILE__` strings they reference.

Calibration: TdTcg2Dxe gives own -12, with its whole closure in PciExpressLib, PciCf8Lib,
DxeAcpiTimerLib, IoLib and the TDINFO debug-level lib: **complete**. TdxDxe gives own +42, which is the
known extra call block in TdxDxeEntryPoint plus register-allocation residue, and a closure of
SetMem64Wrapper/SetMem32Wrapper (140): **complete**. SetMemorySharedOrPrivate pairs 27/25 (477
instructions in both). Both now read as the lane found them.

## Table

| Module | ms t / b / net | own net | closure net | Class | Note |
|---|---|---|---|---|---|
| ConPlatformDxe | 0 / 0 / 0 | 0 | 0 | A | identical multiset |
| DriverHealthManagerDxe | 0 / 0 / 0 | 0 | 0 | A | identical multiset |
| Shell | 0 / 0 / 0 | 0 | 0 | A | identical multiset |
| PciHostBridgeDxe | 0 / 0 / 0 | 0 | 0 | A | identical multiset |
| LegacyBiosDxe | 7 / 5 / +2 | +2 | 0 | A | |
| SecMain | 31 / 19 / +12 | 0 | +12 | A | |
| CpuDxe@1A1E4886 | 92 / 80 / +12 | 0 | +12 | A | SevSnpCreateSaveArea 210 vs 207, reshaped |
| PeiCore | 15 / 0 / +15 | +15 | 0 | A | PeiLoadImageLoadImage +15 (one block, see below) |
| DxeCore | 216 / 231 / -15 | +3 | -18 | A | |
| GSetup | 99 / 81 / +18 | +18 | 0 | A | spread across functions, nothing over +13 |
| Tcg2ConfigPei | 40 / 17 / +23 | 0 | +23 | A | lib: MemEncryptSevIsEnabled (36) |
| BootScriptExecutorDxe | 24 / 0 / +24 | 0 | +24 | A | lib |
| CpuDxe@6490F1C5 | 26 / 0 / +26 | 0 | +26 | A | lib |
| CpuMpPei@EDADEB9D | 110 / 78 / +32 | 0 | +32 | A | SevSnpCreateSaveArea reshaped |
| CpuMpPei@280251C4 | 38 / 3 / +35 | 0 | +35 | A | lib: MemEncryptSevIsEnabled (36) |
| PlatformDxe | 151 / 112 / +39 | 0 | +39 | A | PvUefiLib inlining |
| TrEEAcpi | 98 / 53 / +45 | 0 | +45 | A | DxeTpmMeasurementLib: TpmMeasureAndLogData 195 vs 150 (inlining, as G19 notes) |
| TpmMmioSevDecryptPei | 70 / 11 / +59 | 0 | +59 | A | lib: MemEncryptSevIsEnabled, LShiftU64 |
| Tcg2PlatformPei | 67 / 7 / +60 | 0 | +60 | A | lib: same as above |
| UiApp | 215 / 138 / +77 | 0 | +77 | A | PvUefiLib/UefiBootManagerLib, same as BdsDxe |
| BdsDxe | 550 / 338 / +212 | +27 | +185 | A? | own +27 in BdsEntry (one PvUefi call block, 22); closure is PvUefiLib inlining (balances) |
| Tcg2Dxe | 356 / 146 / +210 | -50 | +260 | A (lib gap) | own balanced; closure ~150 of AmdSvsmLib code (SVSM, `AmdSvsmLib.c`) that our Tcg2Dxe does not link |
| SecurityStubDxe | 912 / 454 / +458 | 0 | +458 | A (lib gap) | own 0; closure: SNP page-state block (265) absent from our build, crypto/measure libs reshaped |
| IoMmuDxe | 386 / 19 / +367 | 0 | +367 | **B (lib)** | SNP page-state block (205+60, string "Invalidate") absent from our build |
| FvbServicesRuntimeDxe | 412 / 2 / +410 | 0 | +410 | **B (lib)** | same SNP block (265), plus ZeroMemWrapper (44) |
| AmdSevDxe | 776 / 125 / +651 | +25 | +626 | **B** | SNP block (265), KVM live-migration code (84+34), String.c (89) |
| PvUefiPei | 284 / 127 / +157 | 0 | +157 | A? | net is PvUefiLib only (GetVariable+GetNextVariableName pair as one target function); PvUefiLib reshaped |
| Tcg2Pei | 342 / 131 / +211 | +25 | +186 | **B** | PEI measured-boot gate missing: ShouldProcessHashExtendEvent (55) + "disabled" path in HashLogExtendEvent (+16..21); EV_NONHOST_INFO-style event (20+32) |
| PvUefiRuntimeDxe | 547 / 123 / +424 | +83 | +341 | **B** | PvUefiRuntimeDxeInitialize lacks a gDS memory-space block (~85); PvUefiQueryVariableInfo +57 |
| QemuFwCfgAcpiPlatform | 1075 / 585 / +490 | +74 | +416 | **B** | three target functions (158+74+42) with strings absent from our build |
| PlatformPei | 1287 / 200 / +1087 | +188 | +899 | **B** (TDX) | IntelTdxInitialize +94, AmdSevInitialize +91, PlatformMemMapInitialization +58; target links MemEncryptTdxLib (634) and AcceptPages (192) |
| TdTcg2Dxe (calibration) | 348 / 0 / +348 | -12 | +360 | A | library closure only |
| TdxDxe (calibration) | 249 / 41 / +208 | +42 | +166 | A | known EntryPoint call block; SetMem64/32 wrappers |

The ABI check found no mismatches, with or without `--abi` (it is a heuristic).

## Class B notes

**PlatformPei (TDX, most important).** Own functions:
- IntelTdxInitialize: +94, built-only 0, at t:0x84e160 to its end. The target adds code after our last
  statement:
  - two PCD sets, each checked with `ASSERT_RETURN_ERROR (PcdStatus)` in `IntelTdx.c`: token 6 =
    0x1600000 and token 7 = 0x20000;
  - a call to 0x8485d4, a 479-instruction function from `MemoryEncryption.c` (MemEncryptTdxLib, the one
    with "TdVmcall(MAPGPA) failed"), with (0, 0x1600000, 0x20). Probably MemEncryptTdxClearPageSharedBit
    or SetPageSharedBit: it marks 32 pages at 16 MiB shared;
  - a call to 0x8423b3 with (0x1600000, 0x20000, 0), probably a memory-allocation HOB.

  Masked tail:
  ```
  pushq $i; popq %rcx; movl $i, %edx; callq @      ; PcdSet(6, 0x1600000)
  pushq $i; popq %rcx; movl $i, %edx; callq @      ; PcdSet(7, 0x20000)
  pushq $i; popq %r8; movl $i, %edx; xorl %ecx, %ecx; callq @   ; MemEncryptTdx*(0, 0x1600000, 0x20)
  movl $i, %ecx; movl $i, %edx; xorl %r8d, %r8d; callq @        ; (0x1600000, 0x20000, 0)
  ```
- AmdSevInitialize: +91, built-only 0, at t:0x84c459, in `AmdSev.c`. The same shape, the SEV
  counterpart.
- PlatformMemMapInitialization (PlatformInitLib): +58. The target prints "Adjusting PciBase for PCIe
  MMCFG support!" and asserts `PlatformInfoHob->LowMemory <= PciBase` and `PciBase <= 0xFEC00000 -
  0x10000000`. None of these strings is in our build.
- Closure:
  - MemEncryptTdxLib `MemoryEncryption.c` (479+92+63) and `AcceptPages.c` (192) are linked in the
    target only. They are pulled in by the blocks above.
  - PlatformDynamicMmioWindow (126) and PlatformReservationConflictCB (37) are ours only. They are
    probably inlined or reshaped in the target.

**Tcg2Pei.** The target has a PEI copy of the measured-boot gate:
- ShouldProcessHashExtendEvent, 55 instructions at t:0x8cf856. It prints "ShouldProcessHashExtendEvent
  called with PcrIndex %x, EventType %x" and runs the same PvUefiGetFirmwareInfo `+0x80` / PCR / event
  allowlist as Tcg2Dxe G46. The constants are 0x80000008, 1, 0x80000006, 6, 0x80000003, 4.
- HashLogExtendEvent skips with "TcgPeiHashLogExtendEvent is disabled for PcrIndex %x, Event %x".
- Neither string is in our build.

Also in the target only:
- t:0x8d0e02, 20 instructions. It builds a 0x20-byte event, PCR 0, type 0x11 (EV_NONHOST_INFO?), and
  calls HashLogExtendEvent with it.
- Its data comes from t:0x8cdb61, 32 instructions. That function returns 4/2/1 from
  MemEncryptSevIsEnabled / SevEsIsEnabled / SevSnpIsEnabled.

All together about +110 of real logic.

**PvUefiRuntimeDxe.**
- PvUefiRuntimeDxeInitialize: +85 at t:0x5bf6. The target adds a run of DXE-services calls through
  a table pointer (probably `gDS`): `callq *0x18(%rax)` (AddMemorySpace if gDS) with 0x1000, then `callq *0x40(%rax)`
  (SetMemorySpaceAttributes) with 0x1000. Each is followed by `ASSERT_EFI_ERROR` in
  `PvUefiRuntimeDxe.c`, lines 0xc6, 0xd3, 0xd6. This probably maps the PvUefi page as a runtime MMIO
  region. Our PvUefiRuntimeDxe.c has no gDS use at all.
- PvUefiQueryVariableInfo pairs at +57 even after its neighbour PvUefiRegisterLockedVariable is merged
  in. This may be PvUefiLib code that only the runtime driver links; worth one look.

**QemuFwCfgAcpiPlatform (G19).** Own net is only +74, but InstallQemuFwCfgTables is a 2005-instruction
pairing with about 1200 differences on each side, so own is unreliable here. The clear part is three
target functions that pair with nothing:
- t:0x6453, 158 instructions: "ACPI PCI PCD Vals: PcdPciIoBase: %Lx, PcdPciIoSize: %Lx
  PcdPciMmio32Base: ...";
- t:0x6367, 74 instructions: "Unregonized PCI descriptor type %x", a switch on descriptor type 1/2 and
  width 0x20/0x40;
- t:0x8cd8, 42 instructions: "Filtered whitelist %x, %x", a loop bounded by 0xb, i.e. the 11-entry
  whitelist.

None of the three strings is in our build. Our source has the whitelist and stage logic, so part of
this may be DEBUG output only, but the code around it (about 270 instructions) is unaccounted for. The
TpmMeasureAndLogData pieces (138+57 against our 150) are the known inlining artifact.

**AmdSevDxe (SEV only, inert under TDX).**
- An 84-instruction target function checks the "KVMKVMKVM" CPUID signature.
- A 34-instruction function references L"SevLiveMigrationEnabled". This is the KVM SEV live-migration
  feature; neither string is in our build.
- Plus the SNP block below, and String.c (47+42) in the closure.
- Own: AmdSevDxeEntryPoint +22.

**SNP page-state block (IoMmuDxe, FvbServicesRuntimeDxe, AmdSevDxe, SecurityStubDxe).**
- Each target DXE module carries a 205-instruction function and a 60-instruction function that our
  build lacks:
  - the 205-instruction one has 8 pushes, the 0xf0000000000000 mask, and the "Invalidate" string of
    the PVALIDATE failure message;
  - our modules link AmdSvsmLibNull (AmdSvsmSnpPvalidate is 1 instruction) and contain no
    "Invalidate" string.
- The PEI modules (SecMain, PlatformPei, TpmMmioSevDecryptPei) do have it in our build.
- So module-status's "SNP page-state reconstructed (U60-U63; DXE uses the raw PVALIDATE path, G47)"
  does not hold for these four DXE drivers: the target's DXE copies still have the full routine. The
  code is library code, SEV-SNP only.

## Likely complete, with residue worth knowing

- **BdsDxe/UiApp/DxeCore**: PvUefiLog\* carry an inlined PvUefiSetMode debug block (+14..+34 each), and
  BmNotifyHost\* are +7..+11. These are balanced by the separate PvUefiSetMode and
  PvUefiStreamOut/In/PortIOCall in ours. PvUefiLib's stream block (271 against our 79+79+111 = 269) is
  only 0.55 similar, so PvUefiLib as a whole is "functional" but not close.
- **Tcg2Dxe**: the target links real AmdSvsmLib code (about 150 instructions around t:0xd66-0xf72,
  `AmdSvsmLib.c`) that our Tcg2Dxe does not. This is SVSM, the parked area.
- **PeiCore**: PeiLoadImageLoadImage +15 with built-only 0. A small block worth a glance, but there is
  no closure gap.

## Limits

- Target function boundaries come from call/lea/data-pointer entry points. A function reached only by
  tail jump or jump table is merged with its predecessor (seen in PvUefiPei). Exact anchors are reliable;
  pairings below a similarity of 0.6 are not.
- "own" relies on the module's `.lib` name, so Google code living in a library (PvUefiLib,
  PlatformInitLib, FallbackEmulationLib) is counted as closure. Look at the per-function list for those.
- The target code end is bounded with our read-only data. Data-like windows dropped afterwards are
  few and mostly symmetric: LegacyBiosDxe 58/58, BootScriptExecutorDxe 23/14, QemuFwCfgAcpiPlatform 6/0,
  one CpuDxe copy 5/0. All others are 0.
- CpuMpPei/CpuDxe copies: the GUID copy's map is taken from `edk2/Build/.../<guid>/DEBUG/` (read only),
  because `out/<snap>/<Name>.map` is whichever copy was copied last.
