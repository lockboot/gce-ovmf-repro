# verify-lead sweep over DIFF modules

Generated 2026-12-24 by `tools/verify-lead.py --all` over the 29 DIFF modules (snap clang-llvmorg-24-init-211-g4584a648-1). Actionable = LAYOUT-ONLY (quick wins: pure __LINE__, flip with placeholder/comment-trim under the standing decisions) and CODE-DIFF (need a decode/reconstruction). PRESENT-AND-EXACT / REGALLOC / MIS-PAIRED functions are omitted.

Ownership: **lane3** = BdsDxe + DxeCore Image.c + Tcg2* + SecurityStubDxe crypto libs (DxeImageVerificationLib, DxeTpm2MeasureBootLib); **lane5** = PvUefi*; **lane4 (me)** = everything else, incl. UefiBootManagerLib BmBoot.c.


## LAYOUT-ONLY


### lane4 (me) (17)

| module | function | lib | delta (built->image) |
|---|---|---|---|
| AmdSevDxe | SetMemoryEncDec | DxeMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| BdsDxe | BmRegisterBootManagerMenu | UefiBootManagerLib.lib | 2832->2791(-41), 2858->2817(-41), 2869->2828(-41) |
| BdsDxe | EfiBootManagerGetBootManagerMenu | UefiBootManagerLib.lib |  |
| BdsDxe | EfiBootManagerRefreshAllBootOption | UefiBootManagerLib.lib | 2740->2699(-41) |
| CpuDxe@1A1E4886 | SevSnpCreateAP | DxeMpInitLib.lib | 234->235(+1) |
| CpuMpPei@EDADEB9D | ProcessLibraryConstructorList | CpuMpPei.lib | 472->474(+2), 475->477(+2), 478->480(+2) |
| CpuMpPei@EDADEB9D | SevSnpCreateAP | PeiMpInitLib.lib | 234->235(+1) |
| DxeCore | DebugClearMemory | PlatformDebugLibIoPort.lib | 331->361(+30) |
| DxeCore | PeCoffEmuProtocolNotify | DxeCore.lib | 164->165(+1) |
| FvbServicesRuntimeDxe | SetMemoryEncDec | DxeMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| IoMmuDxe | SetMemoryEncDec | DxeMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| PlatformPei | SetMemoryEncDec | PeiMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| PlatformPei | SevEsProtocolFailure | PlatformPei.lib | 210->207(-3) |
| QemuFwCfgAcpiPlatform | ProcessLibraryConstructorList | QemuFwCfgAcpiPlatform.lib | 459->454(-5), 462->457(-5), 465->460(-5), 468->463(-5), 471->466(-5), 474->469(-5), 477->472(-5), 480->475(-5), 483->478(-5) |
| SecurityStubDxe | SetMemoryEncDec | DxeMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| TpmMmioSevDecryptPei | SetMemoryEncDec | PeiMemEncryptSevLib.lib | 769->767(-2), 970->968(-2) |
| UiApp | EfiBootManagerRefreshAllBootOption | UefiBootManagerLib.lib | 2740->2699(-41) |

### lane3 (16)

| module | function | lib | delta (built->image) |
|---|---|---|---|
| BdsDxe | NotifyDevPath | PlatformBootManagerLib.lib | 1726->1791(+65) |
| BdsDxe | PlatformBootManagerAfterConsole | PlatformBootManagerLib.lib | 1629->1690(+61) |
| BdsDxe | PlatformBootManagerBeforeConsole | PlatformBootManagerLib.lib | 450->1627(+1177), 467->1640(+1173) |
| BdsDxe | PlatformBootManagerUnableToBoot | PlatformBootManagerLib.lib | 1857->1922(+65), 1858->1923(+65) |
| BdsDxe | QemuUnloadKernelImage | X86QemuLoadImageLib.lib |  |
| SecurityStubDxe | DxeImageVerificationHandler | DxeImageVerificationLib.lib | 1710->1749(+39) |
| SecurityStubDxe | DxeTpm2MeasureBootHandler | DxeTpm2MeasureBootLib.lib | 672->736(+64), 713->777(+64) |
| Tcg2ConfigPei | ProcessLibraryConstructorList | Tcg2ConfigPei.lib | 341->335(-6), 344->338(-6) |
| Tcg2Dxe | MeasureVariable | Tcg2Dxe.lib | 2154->2111(-43) |
| Tcg2Dxe | OnResetNotificationInstall | Tcg2Dxe.lib | 2707->2664(-43) |
| Tcg2Dxe | ProcessLibraryConstructorList | Tcg2Dxe.lib | 703->702(-1), 706->705(-1), 709->708(-1), 712->711(-1), 715->714(-1), 718->717(-1), 721->720(-1), 724->723(-1), 727->726(-1), 730->729(-1), 733->732(-1), 736->735(-1), 739->738(-1), 742->741(-1), 745->744(-1), 748->747(-1), 751->750(-1) |
| Tcg2Dxe | SetupEventLog | Tcg2Dxe.lib | 1904->1861(-43) |
| Tcg2Pei | PeimEntryMA | Tcg2Pei.lib | 1101->1096(-5), 1112->1107(-5), 1189->1184(-5), 1212->1207(-5) |
| Tcg2Pei | PeimEntryMP | Tcg2Pei.lib |  |
| Tcg2PlatformPei | ProcessLibraryConstructorList | Tcg2PlatformPei.lib | 347->341(-6), 350->344(-6) |
| TdTcg2Dxe | ProcessLibraryConstructorList | TdTcg2Dxe.lib | 400->505(+105), 403->508(+105), 406->511(+105), 409->514(+105), 412->517(+105), 415->520(+105), 418->523(+105), 421->526(+105), 424->529(+105) |

### lane5 (1)

| module | function | lib | delta (built->image) |
|---|---|---|---|
| PvUefiRuntimeDxe | ProcessLibraryDestructorList | PvUefiRuntimeDxe.lib |  |

## CODE-DIFF


### lane4 (me) (30)

| module | function | lib |  |
|---|---|---|
| AmdSevDxe | AllowUnacceptedMemory | AmdSevDxe.lib |
| AmdSevDxe | InternalMemEncryptSevCreateIdentityMap1G | DxeMemEncryptSevLib.lib |
| AmdSevDxe | MemEncryptSevLiveMigrationIsEnabled | DxeMemEncryptSevLib.lib |
| AmdSevDxe | ProcessLibraryConstructorList | AmdSevDxe.lib |
| CpuDxe@1A1E4886 | SevSnpCreateSaveArea | DxeMpInitLib.lib |
| CpuMpPei@280251C4 | MemEncryptSevGetEncryptionMask | PeiMemEncryptSevLib.lib |
| CpuMpPei@EDADEB9D | MemEncryptSevGetEncryptionMask | PeiMemEncryptSevLib.lib |
| CpuMpPei@EDADEB9D | SevSnpCreateSaveArea | PeiMpInitLib.lib |
| PlatformDxe | ProcessLibraryConstructorList | PlatformDxe.lib |
| PlatformPei | InternalMemEncryptSevCreateIdentityMap1G | PeiMemEncryptSevLib.lib |
| PlatformPei | MemEncryptSevEsIsEnabled | PeiMemEncryptSevLib.lib |
| PlatformPei | MemEncryptSevGetEncryptionMask | PeiMemEncryptSevLib.lib |
| PlatformPei | MemEncryptSevIsEnabled | PeiMemEncryptSevLib.lib |
| PlatformPei | MemEncryptSevSnpIsEnabled | PeiMemEncryptSevLib.lib |
| PlatformPei | PlatformAddressWidthInitialization | PlatformInitLib.lib |
| PlatformPei | PlatformDynamicMmioWindow | PlatformInitLib.lib |
| PlatformPei | PlatformMemMapInitialization | PlatformInitLib.lib |
| PlatformPei | PlatformQemuUc32BaseInitialization | PlatformInitLib.lib |
| PlatformPei | PlatformReservationConflictCB | PlatformInitLib.lib |
| PlatformPei | ReserveEmuVariableNvStore | PlatformPei.lib |
| PvUefiPei | MemEncryptSevIsEnabled | PeiMemEncryptSevLib.lib |
| QemuFwCfgAcpiPlatform | ApplyPcdWindowOverrides | QemuFwCfgAcpiPlatform.lib |
| QemuFwCfgAcpiPlatform | InstallQemuFwCfgTables | QemuFwCfgAcpiPlatform.lib |
| QemuFwCfgAcpiPlatform | PopulatePciCrsFirmwareData | QemuFwCfgAcpiPlatform.lib |
| SecMain | SecMapApicBaseUnencrypted | SecMain.lib |
| SecurityStubDxe | ProcessLibraryConstructorList | SecurityStubDxe.lib |
| TdxDxe | TdxDxeEntryPoint | TdxDxe.lib |
| TpmMmioSevDecryptPei | MemEncryptSevEsIsEnabled | PeiMemEncryptSevLib.lib |
| TpmMmioSevDecryptPei | MemEncryptSevGetEncryptionMask | PeiMemEncryptSevLib.lib |
| TpmMmioSevDecryptPei | MemEncryptSevSnpIsEnabled | PeiMemEncryptSevLib.lib |

### lane3 (21)

| module | function | lib |  |
|---|---|---|
| BdsDxe | CompareCsvTargetToBootLoader | FallbackEmulationLib.lib |
| BdsDxe | EmulateFallbackShim | FallbackEmulationLib.lib |
| BdsDxe | FallbackEmulationEnabled | FallbackEmulationLib.lib |
| BdsDxe | FindBootCsvDirectory | FallbackEmulationLib.lib |
| BdsDxe | FindBootCsvWithinDirectory | FallbackEmulationLib.lib |
| BdsDxe | GetBootInfo | FallbackEmulationLib.lib |
| BdsDxe | GetFileInfo | FallbackEmulationLib.lib |
| BdsDxe | ProcessCsv | FallbackEmulationLib.lib |
| BdsDxe | ProcessLibraryConstructorList | BdsDxe.lib |
| BdsDxe | StrCaseCmp | FallbackEmulationLib.lib |
| SecurityStubDxe | IsCertHashFoundInDbx | DxeImageVerificationLib.lib |
| SecurityStubDxe | Tcg2MeasureGptTable | DxeTpm2MeasureBootLib.lib |
| SecurityStubDxe | Tcg2MeasurePeImage | DxeTpm2MeasureBootLib.lib |
| Tcg2ConfigPei | MemEncryptSevSnpIsEnabled | PeiMemEncryptSevLib.lib |
| Tcg2Pei | BuildNonHostInfo | Tcg2Pei.lib |
| Tcg2Pei | MeasureNonHostInfo | Tcg2Pei.lib |
| Tcg2Pei | MemEncryptSevEsIsEnabled | PeiMemEncryptSevLib.lib |
| Tcg2Pei | MemEncryptSevIsEnabled | PeiMemEncryptSevLib.lib |
| Tcg2Pei | MemEncryptSevSnpIsEnabled | PeiMemEncryptSevLib.lib |
| Tcg2Pei | ShouldProcessHashExtendEvent | Tcg2Pei.lib |
| Tcg2PlatformPei | MemEncryptSevSnpIsEnabled | PeiMemEncryptSevLib.lib |

### lane5 (38)

| module | function | lib |  |
|---|---|---|
| AmdSevDxe | PvUefiLogBootInfo | PvUefiLib.lib |
| AmdSevDxe | PvUefiPortIOCall | PvUefiLib.lib |
| BdsDxe | PvUefiLogBootInfo | PvUefiLib.lib |
| BdsDxe | PvUefiPortIOCall | PvUefiLib.lib |
| BdsDxe | PvUefiQueryFallbackEmulation | PvUefiLib.lib |
| DxeCore | PvUefiLogModuleLoadEvent | PvUefiLib.lib |
| DxeCore | PvUefiPortIOCall | PvUefiLib.lib |
| PlatformDxe | PvUefiPortIOCall | PvUefiLib.lib |
| PlatformPei | PvUefiPortIOCall | PvUefiLib.lib |
| PvUefiPei | PvUefiGetNextVariableName | PvUefiLib.lib |
| PvUefiPei | PvUefiGetVariable | PvUefiLib.lib |
| PvUefiPei | PvUefiPortIOCall | PvUefiLib.lib |
| PvUefiRuntimeDxe | ProcessLibraryConstructorList | PvUefiRuntimeDxe.lib |
| PvUefiRuntimeDxe | PvUefiGetNextVariableName | PvUefiRuntimeLib.lib |
| PvUefiRuntimeDxe | PvUefiGetVariable | PvUefiRuntimeLib.lib |
| PvUefiRuntimeDxe | PvUefiGoneVirtual | PvUefiRuntimeLib.lib |
| PvUefiRuntimeDxe | PvUefiPortIOCall | PvUefiRuntimeLib.lib |
| PvUefiRuntimeDxe | PvUefiRuntimeDxeInitialize | PvUefiRuntimeDxe.lib |
| PvUefiRuntimeDxe | PvUefiRuntimeRegisterEntry | PvUefiRuntimeDxe.lib |
| PvUefiRuntimeDxe | PvUefiVirtualAddressChangeHandler | PvUefiRuntimeDxe.lib |
| SecurityStubDxe | AllocateAndCopyToSharedPages | PvUefiCryptLib.lib |
| SecurityStubDxe | AuthenticodeVerify | BaseCryptLibPvUefi.lib |
| SecurityStubDxe | CopyFromSharedPages | PvUefiCryptLib.lib |
| SecurityStubDxe | Pkcs7FreeSigners | BaseCryptLibPvUefi.lib |
| SecurityStubDxe | Pkcs7GetSigners | BaseCryptLibPvUefi.lib |
| SecurityStubDxe | PvUefiAuthenticodeVerify | PvUefiCryptLib.lib |
| SecurityStubDxe | PvUefiPkcs7GetSigners | PvUefiCryptLib.lib |
| SecurityStubDxe | PvUefiPortIOCall | PvUefiCryptLib.lib |
| SecurityStubDxe | PvUefiX509GetTbsCert | PvUefiCryptLib.lib |
| SecurityStubDxe | X509GetTBSCert | BaseCryptLibPvUefi.lib |
| Tcg2Dxe | PvUefiGetFirmwareInfo | PvUefiLib.lib |
| Tcg2Dxe | PvUefiGetVariable | PvUefiLib.lib |
| Tcg2Dxe | PvUefiPortIOCall | PvUefiLib.lib |
| Tcg2Pei | PvUefiGetFirmwareInfo | PvUefiLib.lib |
| Tcg2Pei | PvUefiGetVariable | PvUefiLib.lib |
| Tcg2Pei | PvUefiPortIOCall | PvUefiLib.lib |
| UiApp | PvUefiLogBootInfo | PvUefiLib.lib |
| UiApp | PvUefiPortIOCall | PvUefiLib.lib |

## Notes / levers

- **SetMemoryEncDec** is -2 in ALL 6 consumers (AmdSevDxe, FvbServicesRuntimeDxe, IoMmuDxe, PlatformPei, SecurityStubDxe, TpmMmioSevDecryptPei) -- it is the shared BaseMemEncryptSevLib PeiDxeVirtualMemory.c; ONE -2 source fix flips all six (lane4).
- **EfiBootManagerRefreshAllBootOption / BmRegisterBootManagerMenu** (-41) are entangled with BmEnumerateBootOptions' parked stack-colouring layout (the -41 is non-code lines above them); deferred per G24 rev 7 discussion (lane4).
- **ProcessLibraryConstructorList** rows (+2/-5/-6/-1/+105) are AutoGen ctor-list __LINE__ shifts = the library-closure/liborder class (AutoGen placeholder-GUID lever, or the BaseTools null-lib tiebreak wall); lane5 is sweeping the INF-order lever for capped modules.
- **Tcg2Dxe** SetupEventLog/MeasureVariable/OnResetNotificationInstall all -43 (one Tcg2Dxe.c layout fix flips them; lane3). **PeimEntryMA** -5 (Tcg2Pei; lane3, MeasureNonHostInfo header decl).
