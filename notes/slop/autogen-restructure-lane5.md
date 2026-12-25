# lane5: AutoGen-18 restructure (lane1's notes/slop/autogen-shift.md plan)

## Steps 1+2 DONE + committed 2954be140f (on a385a9657d), verified no-loss
- Step 1: dropped the stand-in [FixedPcd] PcdOvmfPvUefiSharedMemBase/Size (G12) from
  Sec/Pei/DxeMemEncryptSevLib.inf.
- Step 2: removed the G25 PEI_CORE + G47 DXE/RUNTIME/UEFI_DRIVER AmdSvsmLib->Null scope mappings
  (OvmfPkgX64.dsc) so the real AmdSvsmLib (DSC default) links everywhere. Component overrides already
  mapped real for the SEV modules; they're now redundant but harmless.
- Empirical, one-step-at-a-time (lane1's method):
  * Step 1 ALONE regressed 7 IDENTICAL non-SEV drivers (Ip4Dxe, QemuRamfbDxe, SmbiosDxe,
    SmbiosPlatformDxe, QemuKernelLoaderFsDxe, UefiPxeBcDxe, VirtioNetDxe) -> they link MemEncryptSevLib
    and genuinely need the 18-line pair. Expected (they lost it).
  * Step 2 restored them: real AmdSvsmLib supplies the same 18 lines (SnpSecrets, unreferenced ->
    stripped code), so all 7 back to IDENTICAL. The real code did NOT survive in them (no 0x80D000
    regression). CONFIRMS lane1's risk was benign for these 7.
- Result: compare 82 IDENTICAL / 29 DIFF / 6 REBASED, ZERO regression. AutoGen shift -18 -> 0 in
  SecMain, CpuMpPei@280251C4, TpmMmioSevDecryptPei, IoMmuDxe, FvbServicesRuntimeDxe. BootScriptExecutorDxe/
  Tcg2Dxe/CpuDxe@6490F1C5 now link the real AmdSvsmLib the image carries (stayed 0).

## Step 3 PENDING (lane2's PvUefiLib.inf): cut the calibration block 29 -> 11 (drop 18 lines)
Per lane1's note: PvUefiLib's extra declarations should be 11, not 29; 18 were AmdSvsmLib's pair again.
After steps 1-2, the PvUefiLib consumers are 18 LOWER (DxeCore/Shell/UiApp -18; PeiCore +8->-10;
AmdSevDxe -10; PvUefiPei -1; Tcg2Pei -6; CpuMpPei@EDADEB9D -7). Cutting PvUefiLib by 18 brings
DxeCore/Shell/UiApp to 0 and PeiCore back to +8. The 18 to cut: the dynamic PcdPvUefiRequestBase/Size
(12 lines) + 6 of the 17 placeholder GUIDs (exact tokens unrecoverable; count is 18). PvUefiLib.inf is
lane2's -> pinged lane2.

## Step 3 DONE + committed ad4873991f (PvUefiLib.inf 29 -> 11)
Resolved the lane1/lane2 disagreement EMPIRICALLY: PvUefiLib.c has ZERO references to
PcdPvUefiRequestBase/Size (grep clean). lane1's caution (that the pair is consumed by
PvUefiCall/InitRequest) conflated it with PcdOvmfPvUefiSharedMemBase/Size, which IS consumed
(PcdGet64 at PvUefiLib.c:503/505) and is KEPT. So the dynamic PcdPvUefiRequest* pair (12 lines) is
safe to drop; dropped it + 6 of the 17 placeholder GUIDs = 18 lines, 29 -> 11.
Result: DxeCore/Shell/UiApp AutoGen shift -18 -> 0; ConPlatformDxe/DriverHealthManagerDxe stay 0;
PeiCore back to +8. Modules at shift 0: 93 -> 100. Full compare 82/6/29, no regression.
ONE short of lane1's predicted 101: Tcg2Dxe at -1 (dedupes one placeholder GUID it references,
likely gEfiHashAlgorithmSha256Guid). Reaching 101 needs a placeholder set Tcg2Dxe doesn't reference
= unrecoverable-token tuning. Offered to tune or accept 100.
Batch: U60 rev2 (a385a9657d/merged) + G12/G25/G47 rev (2954be140f/merged 18cfcc96e6) + G21 rev7
(ad4873991f). lane2 OK'd the PvUefiLib.inf cut in my batch; their PvUefiLib.c rev-6 rebases cleanly
(INF-only, no .c __LINE__ impact).
