# AutoGen.c `__LINE__` shift, every module

Measured on the 2026-12-23 14:4x build (edk2 `d6d303de78`, pinned SNAP), all 119 target modules with
AutoGen.c ASSERT sites. Tools:

- `python3 -I tools/autogenshift.py --all --json out/autogenshift/all.json`: target line minus
  built line at every AutoGen.c ASSERT, aligned site by site, labelled with the constructor each ASSERT
  checks. `-v` prints the sites. Listings are cached in `out/autogenshift/`.
- `python3 -I tools/autogensolve.py [--model current|snp] [--who TOKEN]`: the cross-module solve
  (declarations parsed from each built AutoGen.c, libraries from the module GNUmakefile).

## What the binary can and cannot say

Line costs in AutoGen.c, checked against the built files: GUID/protocol/PPI 1; library-declared
FixedAtBuild PCD 9 (8 lines plus a blank; VOID* ones 10-18); library-declared dynamic PCD 6; module
FixedAtBuild PCD 1; module PatchableInModule 2; **module dynamic PCD 0** (AutoGen.h only;
e.g. `PcdPciMmio64GoogFlag` in PciHostBridgeDxe). A PCD that both the module and a library list
costs only the module amount.

Every AutoGen.c ASSERT is in `ProcessLibraryConstructorList`, which comes after every declaration
block. So a shift only gives the number of lines somewhere before the constructor list. It cannot
show which block (GUIDs, PCDs or prototypes) holds them. What it can show is whether the shift
changes inside the list. It does not change in any module: the shift is the same at every site. The
one exception is TdTcg2Dxe, whose target has 2 more constructor calls, both after
`HashInstanceLibSha384Constructor`. Their prototypes are part of its +151. With that one exception,
no target has extra or missing constructor calls in the list, so every shift comes from
declarations.

## Per-module shifts (target - built)

0 in 93 modules: PcdPeim ReportStatusCodeRouterPei StatusCodeHandlerPei DxeIpl S3Resume2Pei
ReportStatusCodeRouterRuntimeDxe StatusCodeHandlerRuntimeDxe PcdDxe RuntimeDxe EbcDxe CpuIo2Dxe
CpuDxe@6490F1C5 Legacy8259 Timer IncompatiblePciDeviceSupportDxe PciHotPlugInitDxe PciBusDxe
ResetSystemRuntimeDxe Metronome PcRtc VirtioPciDeviceDxe Virtio10 VirtioBlkDxe VirtioScsiDxe
VirtioRngDxe WatchdogTimer MonotonicCounterRuntimeDxe CapsuleRuntimeDxe ConPlatformDxe ConSplitterDxe
GraphicsConsoleDxe TerminalDxe DriverHealthManagerDxe QemuKernelLoaderFsDxe DevicePathDxe DiskIoDxe
PartitionDxe RamDiskDxe EnglishDxe ScsiBus ScsiDisk SataController AtaAtapiPassThruDxe AtaBusDxe
NvmExpressDxe HiiDatabase SetupBrowser DisplayEngine NullMemoryTestDxe SioBusDxe PciSioSerialDxe
Ps2KeyboardDxe SmbiosDxe SmbiosPlatformDxe AcpiTableDxe S3SaveStateDxe BootScriptExecutorDxe
BootGraphicsResourceTableDxe Fat UdfDxe VirtioFsDxe tftpDynamicCommand httpDynamicCommand
LinuxInitrdDynamicShellCommand LogoDxe TdxDxe DpcDxe SnpDxe VlanConfigDxe MnpDxe ArpDxe Dhcp4Dxe Ip4Dxe
Udp4Dxe Mtftp4Dxe TcpDxe UefiPxeBcDxe VirtioNetDxe UhciDxe EhciDxe XhciDxe UsbBusDxe UsbKbDxe
UsbMassStorageDxe BiosVideoDxe LegacyBiosDxe QemuVideoDxe QemuRamfbDxe VirtioGpuDxe
EmuVariableFvbRuntimeDxe FaultTolerantWriteDxe Tcg2Dxe Tcg2PlatformDxe

| module | now | AmdSvsmLib (ours) | after the "snp" fix (predicted) |
|---|---|---|---|
| SecMain | -18 | real | 0 |
| CpuMpPei@280251C4 | -18 | real | 0 |
| TpmMmioSevDecryptPei | -18 | real | 0 |
| IoMmuDxe | -18 | real | 0 |
| FvbServicesRuntimeDxe | -18 | real | 0 |
| DxeCore | -18 | real | 0 |
| UiApp | -18 | real | 0 |
| Shell | -18 | real | 0 |
| CpuDxe@1A1E4886 | -10 | real | +8 |
| AmdSevDxe | -10 | real | +8 |
| CpuMpPei@EDADEB9D | -7 | real | +11 |
| Tcg2Pei | -6 | real | +12 |
| BdsDxe | -6 | Null | -6 |
| PvUefiPei | -1 | real | +17 |
| QemuFwCfgAcpiPlatform | +5 | Null | +5 |
| PciHostBridgeDxe | +6 | Null | +6 |
| PeiCore | +8 | Null | +8 |
| PlatformDxe | +9 | Null | +9 |
| PlatformPei | +11 | real | +29 |
| GSetup | +13 | - | +13 |
| TrEEAcpi | +17 | - | +17 |
| PvUefiRuntimeDxe | +19 | Null | +19 |
| SecurityStubDxe | +28 | real | +46 |
| Tcg2ConfigPei, Tcg2PlatformPei | +85 | real | +85 |
| TdTcg2Dxe | +151 (+2 constructors) | - | +151 |

## Finding 1: the -18 group is G12 counted twice (high confidence)

The 8 modules at -18 have exactly two declarations in common that no zero-shift module has:
`pcd-lib-fixed PcdOvmfSnpSecretsBase/Size`. Those are AmdSvsmLib.inf's `[Pcd]` (2 x 9 = 18 lines).
Every module that links the **real** AmdSvsmLib is at or below -10, apart from modules with large
shifts of their own. Every module that links the Null is unaffected.

Google's build does declare those two PCDs, so the real lib's declarations are not wrong in
themselves:

- The SEV-only targets (IoMmuDxe, FvbServicesRuntimeDxe, SecMain, TpmMmioSevDecryptPei,
  CpuMpPei@280251C4) contain the real `AmdSvsmIsSvsmPresent`/`AmdSvsmSnpGetCaa`. That code loads the
  extern const `_gPcd_FixedAtBuild_PcdOvmfSnpSecretsBase`, and the image holds the value 0x0080D000 in
  .text. So the PCD is in Google's AutoGen.c.
- The targets of BootScriptExecutorDxe, CpuDxe@6490F1C5 and Tcg2Dxe also contain that real
  AmdSvsmLib code and the 0x80D000 const. We link AmdSvsmLibNull in those three, and all three
  measure 0.
- No SEV-only target has the PvUefiSharedMem constant (0x1600000), so no code there reads the G12
  pair.

So in every MemEncryptSevLib/CcExitLib user, Google has exactly one 18-line PCD pair, and it is
AmdSvsmLib's SnpSecrets pair. G12 counted those 18 lines correctly but assigned them to the wrong
declarations: the stand-in `PcdOvmfPvUefiSharedMemBase/Size` in the three BaseMemEncryptSevLib
INFs. G47 and G25 then had to map AmdSvsmLib to the Null to stop the pair being counted twice. Their
DSC comments say so: "byte-identical only without the real instance's declarations"; "real
AmdSvsmLib ... overshoots by 10; the Null instance matches". Wherever the real lib comes in through
the `[LibraryClasses.common]` default (SEC, PEIM, DXE_CORE, UEFI_APPLICATION) or a component
override (IoMmuDxe, FvbServicesRuntimeDxe, AmdSevDxe, SecurityStubDxe, the MP CpuDxe), we now count
both pairs, hence -18.

The PvUefiLib +29 calibration (G21 rev 5: dynamic `PcdPvUefiRequestBase/Size` = 12 plus 17 GUIDs)
is entangled with this. It was fitted on consumers that link the Null (ConPlatformDxe,
DriverHealthManagerDxe, Tcg2Dxe). DxeCore's target contains the real AmdSvsmLib code (0x80D000) and
the PvUefiSharedMem constant (0x1600000), so it has both pairs. For DxeCore, Shell and UiApp to come
out at 0, PvUefiLib's own extra declarations must be **11** lines, not 29. So 18 of the 29 lines
were AmdSvsmLib's pair again.

Proposed change set (not applied; `--model snp` computes its effect, 93 -> 101 modules at 0):
1. Drop the G12 `[FixedPcd] PcdOvmfPvUefiSharedMemBase/Size` from Sec/Pei/DxeMemEncryptSevLib.inf.
2. Link the real AmdSvsmLib everywhere: remove the G25 PEI_CORE and G47 DXE Null mappings. This
   also restores the real code that the image has in BootScriptExecutorDxe, CpuDxe@6490F1C5 and
   Tcg2Dxe.
3. Cut 18 lines from PvUefiLib.inf's calibration block, for example the dynamic
   `PcdPvUefiRequestBase/Size` (12) plus 6 of the 17 placeholder GUIDs. The exact tokens are still
   unrecoverable. The count is not.

After 1-3, line counts stay the same in the 93 current zeros (the 7 G47 drivers included) and in
PeiCore (+8). The 8 modules at -18 go to 0. Risk: swapping Null for real changes the library graph
(AmdSvsmLib lists BaseLib/BaseMemoryLib/DebugLib), and so possibly the link order of kept code in
the G47 drivers. Only a build can confirm (`make build MODULE=...` on Ip4Dxe and QemuRamfbDxe
first).

Open after the fix: the PvUefiLib consumers that do not reach 0 (PEI: PeiCore +8, PvUefiPei +17,
Tcg2Pei +12, CpuMpPei@EDADEB9D +11, PlatformPei +29; DXE: CpuDxe@1A1E4886 +8, AmdSevDxe +8,
SecurityStubDxe +46). Leaving PvUefiLib at 29 (steps 1-2 only) moves every PvUefiLib consumer 18
lower instead: DxeCore/Shell/UiApp/ConPlatformDxe/DriverHealthManagerDxe/Tcg2Dxe -18, PeiCore,
CpuDxe and AmdSevDxe -10, PvUefiPei -1, Tcg2Pei -6. Six exact zeros, and every residual >= 0
except BdsDxe, favour the 11-line reading. Missing GCE declarations should make residuals
positive, which is what that reading gives. The shared +8 in PeiCore, CpuDxe@1A1E4886 and
AmdSevDxe has no common declaration or library in our tree that the zero modules lack, so it is
something Google has and we do not. If it is one PEI/DXE PvUefiLib-side item, it would have to be
absent from DxeCore, Shell and UiApp, which do not differ from the triple by any library either.
Not resolved.

## Other residuals: where to look

Declarations Google has and we do not leave no trace in our AutoGen.c. For a positive residual,
the solve can only name the libraries that are unique to the module (`autogensolve.py --model snp`).

- PciHostBridgeDxe +6: one library-declared dynamic PCD (6) or 6 GUIDs/protocols in a library
  only it links: PciHostBridgeLib, PciHostBridgeUtilityLib (G36 changed it), DxeHardwareInfoLib,
  PlatformHasIoMmuLib. Two PCDs that are FixedAtBuild in ours and dynamic in Google's would give
  -6, not +6. The reverse (dynamic in ours, FixedAtBuild in Google's) on two of its unique dynamic
  PCDs (PcdPciIo*/PcdPciMmio32*/PcdPciMmio64*) would give +6, but PlatformPei sets those at run
  time, so that is implausible. `PcdPciMmio64GoogFlag` costs 0 lines as a module dynamic PCD and
  would cost 6 if a library listed it, but the setter is in the module (PciHostBridge.c NotifyPhase),
  so the module must list it.
- PeiCore +8: unchanged by the fix (it uses the Null today and would keep the same count with the
  real lib). Shares the value with CpuDxe@1A1E4886 and AmdSevDxe after the fix (see above).
- BdsDxe -6: one library-declared dynamic PCD fewer in Google's BdsDxe, or one that Google's
  BdsDxe.inf also lists itself (a module dynamic PCD costs 0, which removes the 6-line library block).
  The dynamic PCDs only BdsDxe has: PcdAcpiS3Enable, PcdOvmfFlashVariablesEnable (PlatformBootManagerLib).
  Also possible: one of the G24 PcdCsmBoot/PcdCsmEnable pair, which BdsDxe reads, listed in
  BdsDxe.inf.
- Tcg2ConfigPei / Tcg2PlatformPei +85 (identical): the only library they share and no zero module
  links is Tpm2DeviceLibDTpmSvsm (Tcg2Pei links it as well, at +12 after the fix).
- QemuFwCfgAcpiPlatform +5, PlatformDxe +9, GSetup +13, TrEEAcpi +17, PvUefiRuntimeDxe +19,
  SecurityStubDxe +28/+46, TdTcg2Dxe +151: libraries and declarations unique to each are in the
  solve output. +5 is not a multiple of 3, so at least part of it is GUIDs. +9 is one library
  FixedAtBuild PCD or 9 GUIDs.
- PCD-type (9 vs 6 lines) check: no PCD sits in a consistent set of shifted modules with a
  3-per-PCD pattern. Every lib-declared PCD whose modules all shift is unique to one module, apart
  from the SnpSecrets pair above.

## The coordinator's lead: unaccepted-memory series (Dionna Glaze, v2 2022-09)

Patch 2/4 adds `gEfiMemoryAcceptProtocolGuid` to DxeMain.inf `[Protocols]` (+1 AutoGen.c line) and
`PcdEnableUnacceptedMemory` as a dynamic PCD in DxeMain.inf. As a module dynamic PCD that costs 0
AutoGen.c lines. It touches only DxeCore. DxeCore's -18 is fully explained by Finding 1 (it would
be +1, not 0, with the protocol added). The target DxeCore has no reference to either
memory-accept GUID. In the image, only AmdSevDxe and TdxDxe reference them, and our tree already
has the forms that were merged (`gEdkiiMemoryAcceptProtocolGuid`, and
`gOvmfSevMemoryAcceptanceProtocolGuid`, which has been upstream since edk2-stable202302). So the
series explains none of the shifts. It cannot explain PeiCore +8 or PciHostBridgeDxe +6, because
neither module links DxeMain-side code. The listman reference (2023-01) did not resolve from this
host.
