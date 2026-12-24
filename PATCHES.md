# Patch ledger: reconstructing GCE's OVMF fork

Every change applied on top of upstream edk2 to reproduce the GCE firmware, with its origin and the
binary evidence for it. One entry per logical change. Keep this in step with the `goog-repro` branch
in `./edk2`; when an entry changes status, update it here in the same step.

**Target:** `images/gce-ovmf-tdx-624ac419.fd` (build hash `eeea154c3ea9f6621a3a6be172c940339747`).
**Base:** `edk2-stable202302` = `f80f052277c88a67c55e107b550f504eeea947d3`.
**Toolchain (pinned):** LLVM trunk, Chromium snapshot `clang-llvmorg-24-init-211-g4584a648-1`
(2026-07-17; 24-init-455 equivalent, see Toolchain findings); NASM 3.01 (3.00-3.02
equivalent so far). See Toolchain findings.

**Status: `EnglishDxe` is byte-identical to the target** (`make build SNAP=<above> MODULE=...EnglishDxe.inf`
then `make compare`).

Kinds:
- **backport**: an upstream edk2 commit newer than the base, cherry-picked as is.
- **revert**: an upstream commit at or before the base that the target does not contain.
- **gce**: a Google-only change, reconstructed from the binary. Names (functions, PCDs) are ours
  unless stated; the binary carries no symbols, so only behaviour and layout are evidence.
- **build**: toolchain, flags, DSC/FDF configuration, or non-source inputs.

Branch conventions (`goog-repro` in `./edk2`, on top of `edk2-stable202302`): one commit per entry.
Upstream backports are `git cherry-pick -x` (the message keeps the upstream hash); reconstructed and
build changes are titled `GCE <ID>: ...` and point back here. When an entry is revised, amend or add a
fixup commit for that entry and update its Commit column. Commit hashes below are local until the
branch is pushed to the fork; rebasing changes them, so re-check the column after any rebase.
`OvmfPkg/Csm/Csm16/Csm16.bin` (B3) stays untracked pending a decision on redistributing it.

Status: **applied** (in the tree), **verified** (the affected code is byte-identical in at least one
module), **observed** (seen in the target, not yet applied), **ruled-out** (tested, does not match).

Evidence addresses are RVAs in the target `EnglishDxe` unless stated (the module used to pin the
build, see `REPRODUCE.md`). Disassembly: `make asmdiff MOD=<Module>`.

## Base selection

Chosen by matching the image's ~5,000 debug/assert strings against each tag's source. Hits per tag:
202208 2988, 202211 3006, **202302 3077**, 202305 3065, 202308 3058, 202311 3057, 202402 2941.
Strings present at 202302 but reworded by 202305 (UsbBus `%r` messages) put the base at or just
after 202302; CSM (removed upstream in 202402) is still present. Google's own statement
(gce-tcb-verifier issue #38, 2024-08) is also "edk2-stable202302 + patches".

## Entries

**Security column:** *critical* = changes or hides what the firmware trusts (who decides what boots,
what the host can see or change, unreviewable binaries); *review* = behaviour an auditor should read
(confidential-computing detection, TDX/SEV interfaces, host-provided inputs, crypto implementation);
*none* = affects only the bytes (toolchain, layout, line numbers, link order), needed for the hash match
but not for the trust question. See README "Security findings" for the summary.

| ID | Kind | Status | Security | Change | Origin | Commit |
|---|---|---|---|---|---|---|
| B1 | build | verified | none | No LTO: drop `-flto` from `DEBUG_CLANGDWARF_X64_{CC,DLINK}_FLAGS` | inferred from binary | `7a5a3c7923` |
| B2 | build | verified | review | `PcdDebugPropertyMask` 0x2F -> 0x4F | target PCD data | `efacddaaab` |
| B3 | build | applied (untracked file) | critical | `OvmfPkg/Csm/Csm16/Csm16.bin` extracted from target | target FFS | - |
| G0 | gce | verified | review | `IoLibInternalTdx.c`: `IsTdxGuest()` back to cached `TdIsEnabled()` (pre-`7012cb73c4` body), CcProbeLib dependency kept | reconstructed; relates to upstream 2022-04-19, Min Xu | `f70c62e339` |
| U1 | backport | verified | review | `07c49d5d40` TDVMCALL expose-regs mask 0xffec -> 0xffcc | upstream 2024-02-27, Ceping Sun | `684b2e8d9a` |
| G1 | gce | verified | review | `PlatformDebugLibIoPort`: ASSERT report to host port 0x504, reset-on-assert bit 0x40 | reconstructed | `791430ce80`, `0fbf22e8ec` |
| G2 | gce | verified | review | `TdVmcall.nasm`: second TDVMCALL entry point, mask 0xffffffcc | reconstructed | `b1e7dd6f52` |
| G3 | gce | verified (line filler) | none | `SafeString.c`: +7 lines above `StrnLenS`, content unknown | reconstructed | `782eae3c1d` |
| U4 | backport | verified | none | `a257988f59` CLANGDWARF `-Wl,-z,notext` | upstream 2023-04-03, Ard Biesheuvel | `713fe11ac3` |
| U5 | backport (adapted) | applied | none | `9ccf8751a7` `push strict dword` -> `qword` for NASM 3, applied to `Xcode5ExceptionHandlerAsm.nasm` | upstream 2025-11-03, Gerd Hoffmann | `c6b82c342c` |
| U6 | backport | applied | review | `9389b9a208` `TD_RETURN_DATA`: `NumVcpus` before `MaxVcpus` (spec order) | upstream 2024-06-26, Xiaoyao Li | `f8724fa6b9` |
| G4 | gce | applied | review | `TdCall.nasm`: second TDCALL entry point with a fifth input in R9 | reconstructed | `dfd0c11439` |
| B7 | build (DSC/DEC/INF) | verified | review | Dynamic PCD set as in the image: both PCD databases byte-identical. Changed defaults, PCDs made dynamic, SVSM vTPM PCDs (U11 interim), GCE-only PCDs (names ours) listed in their consumers' INFs | PCD databases + consumer code (`tools/pcdslots.py`, `tools/pcdusers.py`) | `1c9fe98c19`, `be490a8970`, `591b705b0d` |
| U11 | backport | parked (PCDs only) | review | Upstream SVSM series (`AmdSvsmLib`) and SVSM vTPM `e868ece3c7`: `AmdSvsmLib.c` and `SVSM` strings in SecMain, PlatformPei, AmdSevDxe and all Tcg2 modules | target strings, PCD slots 14/15 | - |
| U12 | backport (adapted) | verified | none | CLANGDWARF HII resource sections: `11f62f4cc0`, `ecbc394365`, `c6f47e678f` (OBJCOPY_PATH, RC_PATH=llvm-objcopy, no CLANGGCC rule family); IA32/X64 only | upstream 2023-05-09, Rebecca Cran; LogoDxe `.rsrc` | `2e9a8194ae` |
| G8 | gce | observed | none | `VirtioLib` `VirtioRingInit`: used-ring start computed as `ptr + ((Base - ptr) & 0xFFF)` instead of upstream `Base + ALIGN_VALUE(ptr - Base, 4K)`; makes the function ~10 bytes longer in every virtio driver | target code (VirtioRngDxe: only differing function) | - |
| G9 | gce | verified | none | `OvmfPkg/SataControllerDxe` `IdeInitSetTiming`: program PIIX3/PIIX4 IDE timing registers (0x40/0x42 bit 15) instead of upstream's no-op | reconstructed from target | `900e19ac2f` |
| G10 | gce | verified | review | CC detection: `ConfidentialComputingGuestHas` probes CPUID 0x8000001F + SEV_STATUS MSR instead of `PcdConfidentialComputingGuestAttr`; `MemEncryptTdxIsEnabled` = cached `TdIsEnabled()` | reconstructed from target | `faf1830cc2`, `2ef64f6613` |
| G11 | gce | verified (functions) | review | `QemuFwCfgDxeLib` constructor: fw_cfg `etc/csm-boot`, `etc/disable-csm`, `goog/early-pci` into the B7 PCDs | reconstructed from target | `5e7405dda3` |
| G12 | gce | verified | none | BaseMemEncryptSevLib (Dxe/Pei/Sec) INFs list `PcdOvmfPvUefiSharedMemBase/Size` (+18 AutoGen.c lines in every module linking it) Rev (lane5, 2026-12-23, AutoGen analysis notes/autogen-shift.md): the 18 AutoGen lines attributed here to a PcdOvmfPvUefiSharedMem pair in the three MemEncryptSevLib INFs are in fact AmdSvsmLib.inf's own PcdOvmfSnpSecretsBase/Size; the stand-in pair is removed and the real AmdSvsmLib is linked wherever the image has it. | AutoGen ASSERT line offsets correlated with the library set | `55ae4f15ee` `18cfcc96e6` |
| U13 | backport | verified | none | `3fab32d41d` NetworkPkg: TcpIcmpInput initializes IcmpErrIsHard/IcmpErrNotify (+DxeHttpLib) | upstream 2022-11-08 Michael Kubacki, in 202305 | `16f2fd24a0` |
| U14 | backport | verified | none | `27727338b2` PciHotPlugInitDxe: no IO reservation by default; `638dfb4135` fix IO window size | upstream 2023-05/06 Gerd Hoffmann | `abd2590310`, `61618b34f7` |
| G13 | gce | verified | none | VirtioScsiDxe accepts MaxChannel 0 or 1 (upstream: 0 only) | reconstructed from target | `420721f0af` |
| G14 | gce | verified | review | PciHotPlugInitDxe takes resource-reservation hints from Google (vendor 0x1AE0) PCI bridges as well as Red Hat ones | reconstructed from target | `d1488a13fa` |
| G15 | gce | verified | review | SmbiosPlatformDxe: SMBIOS tables from fw_cfg `etc/smbios/smbios-tables-uefi` (fallback `smbios-tables`), no PcdQemuSmbiosValidated gate; last-structure/done flags for SmbiosDxe | reconstructed from target | `bae73b0610` |
| G16 | gce | reconstructed (semantic) | critical | TdxDxe: TdxDxeEntryPoint fetches a TD quote from the VMM at boot (TDCALL TDG.MR.REPORT, then TDVMCALL GetQuote 0x10002 through a buffer shared with MemEncryptTdxSetPageSharedBit; the quote is not kept: no HOB, variable, protocol or RTMR extend) and enables reduced-#VE and topology enumeration from TD features0 via TDG.VM.RD/WR on TDCS control fields, with an x2APIC-ID check. Image inlines the block; ours has two static helpers (TdxDxeEntryPoint 0.734 similar) Rev 2 (lane4): TdxDxe zeroes the TD_RETURN_DATA buffer before each TDG.VM.RD read (an initialiser for the first, explicit SetMem64 for the X2APIC-topology and TDCS_CTL reads), and builds the TdReport and GetQuote request header with SetMem64/SetMem32 (TdReport zeroed; version 1; INLEN 0x400) instead of ZeroMem and pointer stores; upstream passes an uninitialised stack buffer. Hygiene only: the field relied on (Data[2]) is read solely on the TDCALL success path, which writes it. TdxDxe 832 -> 64 B short, 144/148 functions exact. Rev 3 (lane4): our explanatory comment removed and 50 code-free "(placeholder, ours)" lines at TdxDxeEntryPoint, so all three TdxDxe.c ASSERT __LINE__ values match the image. Rev 4 (lane4): the TD report (1 page, 1 KiB aligned) and TD quote (2 pages, 4 KiB aligned) buffers are freed with FreeAlignedPages, as in the image; ours used FreePages (code-identical in UefiMemoryAllocationLib, so benign, but the wrong pairing). TdxDxe 145/148 exact. Rev 5 (lane4): the MemEncryptTdxSetPageSharedBit/ClearPageSharedBit status checks in the TdQuote path use `!= EFI_SUCCESS` (the image tests with testq/je, which EFI_ERROR cannot produce); the cold-block layout of TdxDxeEntryPoint then matches. Residue: register allocation and stack colouring of existing locals (every image stack slot maps to a local we have). | target strings + control flow; not upstream; lane3 session | `0a7cff5818` (lane3 `e74664401f`) `603ce5a948` `a79866e97f` `c4b53d5489`, rev 5 `a2f9dc6825` |
| G17 | gce | reproduced | review | NvmExpressDxe: `NvmExpressDriverBindingSupported` refuses Google NVMe controllers (vendor 0x1AE0) marked non-boot by a vendor-specific PCI capability (ID 9, dword+4 >= 5, bit 0 of dword+8 set), via external helper `NvmeIsNonBootDisk`: logs " == Skipping NVMe disk that is not a boot disk" (DEBUG_VERBOSE) and returns EFI_UNSUPPORTED | target code + strings; not upstream; lane3 session | `0bc972c719` |
| U15 | backport | verified | none | `33f517445b` SmbiosDxe: pointer and buffer overflow (CodeQL) fixes | upstream 2022-11-08 Erich McMillan, in 202305 | `68b4c02da8` |
| G18 | gce | verified | none | SmbiosDxe: handle-in-use check only after installation (Flag2); SMBIOS tables built only at the last record (Flag1) | reconstructed from target | `50fa708cd8` |
| G19 | gce | reconstructed (semantic) | critical | QemuFwCfgAcpiPlatform: GCE extends the fw_cfg table-loader with vendor commands AddPciHoles (0x80000001), CompareOnly (0x80000002), AddPciRootStage1/2 (0x80000003/4) and DumpBytes (0x80000005); GetPciInfo enumerates per-bus PCI windows; AddPciRoot patches per-bus 16/32/64 windows and the `etc/pci-crs-whitelist` allowlist (11 entries, Stage1 [0..4), Stage2 [4..11)) into the ACPI blobs at host-specified offsets. Measurement gap (confirmed end to end; TdTcg2Dxe does not re-measure the installed tables, which are not in MRTD): the blobs are measured into RTMR0 at download by upstream code, before these GCE commands patch in the host values, and the whitelist file is never measured. Compare Only approximated as install error tolerance. TpmMeasureAndLogData's difference is an inlining artifact, not a GCE change Rev 3 (lane4, gap audit): before writing the allowlist, STAGE1/STAGE2 clamp each of the 11 host etc/pci-crs-whitelist entries to the bus's 32-bit PCI window (Base raised, End lowered, entry disabled with Base=0 if empty), so the host cannot widen the _CRS windows beyond the root-bridge windows the firmware configured; but those windows are themselves derived from host-provided platform data (PlatformInfoHob: memory map and fw_cfg) and are not in MRTD, so the finding stays critical. GetPciInfo re-applies PcdPci*Base/Size (read, not set) to the largest root bridge of each class; an unrecognized ACPI descriptor type now aborts PCI info collection, as in the image. The two helpers are inline here (out of line in the image; an out-of-line version failed GenFw under full LTO). Rev 4 (lane4): on an ACPI table install error the image does not roll back; it continues installing the remaining tables (the last error persists) and, in DEBUG builds outside compare-only mode, asserts once after the loop (ASSERT (!EFI_ERROR (Status) || CompareOnly)); ours now does the same. Rev 5 (lane4): the PCI-info path uses the image's design: a 0x28-byte per-bridge record with presence flags (+0x1e) and seen-descriptor flags (+0x1f), out-of-line descriptor-parse and PCD-pass helpers, the Stage1 handler deciding 64-bit window presence from the flag rather than a non-zero base, and the diagnostic DEBUGs gated on a confidential guest; the module links MemEncryptSevLib/MemEncryptTdxLib for those checks. The _CRS windows the guest sees are unchanged. Rev 6: ApplyPcdWindowOverrides selects the largest window with ternaries (cmov), as in the image. Rev 7 (lane1 subagent): GetPciInfo is out of line (EFIAPI, INT32 count) and gets the root-bridge handles with LocateHandle into a growing buffer (AllocateZeroPool(8); on EFI_BUFFER_TOO_SMALL it logs, calls ReallocatePool and retries); an out-of-line helper does HandleProtocol + Configuration; on failure the count is 0 and the array freed, but the pointer is still returned. InstallQemuFwCfgTables calls it right after the loader size check (NULL: 'Unable to get PCI INFO', EFI_OUT_OF_RESOURCES); the bus array is freed after the loader buffer; the one ASSERT (!EFI_ERROR || CompareOnly) is at the end. The second pass is upstream: an install error rolls back (supersedes Rev 4). A CompareOnly command with Flags BIT1 ends the run through the rollback path (WritePointers undone, blobs freed, no tables installed, EFI_PROTOCOL_ERROR). AddPciHoles/Stage1 checks are `Size < Off || Size - N < Off` plus a literal `Size < 0x21` check (meaning not decoded). Stage1 checks only the 32/64-bit window offsets, writes with CopyMem, and takes 64-bit presence from Window64Base != 0 (supersedes Rev 5's flag statement). An unknown bus in Stage1/2 is an error; stage done-flags are bits 0/1 of a byte at +0x20; Stage2 has no offset checks. DumpBytes is {File, Offset, Length}; out of range is an error; it prints 8 bytes per line. FilterPciCrsWhitelist(whitelist, bus) zeroes the whole emptied entry. The PCI DEBUGs are not CC-gated, so MemEncryptSevLib/MemEncryptTdxLib come out of the INF (supersedes Rev 5). Residue: register allocation and block placement in InstallQemuFwCfgTables, PopulatePciCrsFirmwareData and ApplyPcdWindowOverrides (gapaudit net -16, closure 0). Names ours: GetRootBridgeConfiguration, StageFlags, GCE_PCI_STAGE1_DONE/STAGE2_DONE, Below4G. Rev 8 (lane4): the two etc/pci-crs-whitelist validation DEBUG strings in PopulatePciCrsFirmwareData start with a space (" %a: ...") as in the image .rodata; InstallQemuFwCfgTables error blocks decoded, DEBUG string set identical. Checked (lane4, 2026-12-24): InstallQemuFwCfgTables' bounds checks on the host-provided loader commands (AddPciHoles window fields, minimum size, DumpBytes and stage commands) use the same comparisons, values and widths as the image; the remaining difference in that function is block placement and register allocation. | target strings + control flow; same exposure fixed in project-oak/oak#5203 per lane3 (not verified here); not upstream; lane3 session | `547a1efc10`, `a02f53f674`, `21fe5400c3`, `bc45fc6bdf`, `ecc8821f46` `2587e314a3` `836ef6758d` `5cd1fa1b4e` `4a2e06643b`, rev 7 `bad14c30ad`, rev 8 `c1391ce7bc` |
| U16 | backport | verified | none | `9d3fe85fcc` Ip4Dxe: Fix Reset To Default (free address arrays) | upstream 2023-12-14 Ashish Singhal | `95b7b66a20` |
| U17 | backport | verified | review | `1b53515d53`, `fac297724e` UefiPxeBcDxe: CVE-2023-45234, CVE-2023-45235 (PixieFail) | upstream 2024-01-26 Doug Flick | `09e85dbab5`, `1d3d5c73a2` |
| U18 | backport | verified | none | `f35d3a5bd3` PciSioSerialDxe: VerifyUartParameters logs at DEBUG_VERBOSE instead of DEBUG_INFO (upstream 2025-01, Google author) | upstream | `5343db6629` |
| U19 | backport | verified (function) | user | `35f6a2780e` OvmfPkg/TdxDxe ApRunLoop.nasm: clear the GPRs and clear the RBP bit of the TDVMCALL mask before the AP mailbox-loop tdcall (cherry-picked -x). AsmRelocateApMailBoxLoopStart byte-matches the image with U20 | upstream; lane3 session | `8bad884fb5` |
| U20 | backport | verified (function) | user | `c1eb477e06` OvmfPkg/TdxDxe ApRunLoop.nasm: clear the RBX bit of the TDVMCALL mask (mask 0xFFC4 as in the image) (cherry-picked -x) | upstream; lane3 session | `2563d6e630` |
| U23 | backport (adapted) | verified (functions) | none | `370c55b2ba` MdePkg: TcgSp800155Event3 type info (verbatim) and `7097c97bde` SP800-155 Event3 recognition in Is800155Event, adapted to SecurityPkg/Tcg/TdTcg2Dxe (Is800155Event exact; not the later `0bb4cf0228`). rev 2: the same change in Tcg2Dxe (Is800155Event exact there too) | upstream; lane3 session | `057e9cabe9`, `7b490d0181`, `b4ddc99402` |
| U24 | backport (adapted) | verified (compare) | none | `3f28aa2fb0` partial: only the CCAttrTypeMask and CCAttrFeatureAmdSevEsDebugVirtualization enumerators that U58's vTPM shim uses. The masked CC_GUEST_IS_TDX/SEV macros are left out: the full commit made 7 identical DXE drivers differ in ConfidentialComputingGuestHas, so the image does not have them. CCAttrFeatureMask (64-bit, widens the enum) is left out too | upstream; lane3 | `9fedd96c92` |
| U28 | backport | verified (functions) | review | `6b256cef01` PlatformPei: SP800-155 platform-ID events from fw_cfg `opt/org.tianocode/sp800155evt/%d` become GUID HOBs that the TPM code logs (upstream 2024-06, Google author); PlatformIdRegisterEvent/PlatformIdInitialization exact | upstream; lane2 session | `bbb35a1ef1` (lane2 `3440971844`) |
| U29 | backport | verified (functions) | review | `e3fa6986ae` CcExitLib: #VC instruction-emulation hardening (CVE-2024-25742), inlined in InternalVmgExitHandleVc in the image | upstream; lane1 subagent | `c1924def07` |
| U30 | backport | verified (build) | none | `8a6471819b` MdePkg: GHCB APIC ID retrieval definitions | upstream; lane1 subagent | `b8f8d5ad29` |
| U31 | backport (adapted) | verified (functions) | review | `5bdb091133` MpInitLib: always use SEV-SNP AP Create if the GhcbApicIds HOB is present; conflicts resolved keeping only this series' hunks | upstream; lane1 subagent | `c859231553` |
| U32 | backport | verified (functions) | review | `4bd3b5ab13` PlatformPei: retrieve APIC IDs from the hypervisor (GHCB APIC_ID_LIST) | upstream; lane1 subagent | `d31b3daa80` |
| U43 | backport | verified (build; no module change) | none | `8ccbf075f0` MdePkg/Register/Amd: SVSM CAA/protocol definitions. Foundation of the SEV-SNP SVSM series that the MP copies of CpuMpPei/CpuDxe (EDADEB9D, 1A1E4886) and SecMain carry; inert on a TD (notes/svsm-tdx-reachability.md) | upstream; lane2 | `e8e6907c9e` |
| U44 | backport | verified (build; no module change) | none | `c0bf953fe8` MdePkg/BaseLib: AsmVmgExitSvsm (VMGEXIT with SVSM calling convention); unreferenced so far, linker-stripped | upstream; lane2 | `65f1a6e199` |
| U45 | backport (adapted) | verified (build; no module change) | none | `30d274e354` UefiCpuPkg: AmdSvsmLib class + Null instance; UefiCpuPkg.dsc copyright conflict resolved | upstream; lane2 | `26e535df50` |
| U46 | backport (adapted) | verified (build; no module change) | review | `6ced1e91ef` OvmfPkg/AmdSvsmLib real instance (SVSM_CORE_PVALIDATE / CREATE_VCPU via the CAA); DSC conflicts resolved keeping GCE's GCE_CRYPTO BaseCryptLib block, upstream's BaseCryptLib change dropped; mapped in OvmfPkgX64 (and AmdSev/CloudHv/Microvm). Defined but not yet consumed (consumers start at U47 MpInitLib) | upstream; lane2 | `69bd99711f` |
| U47 | backport (adapted) | verified (build; semantic) | review | `ee89b59430` MpInitLib: set/clear the VMSA through AmdSvsmSnpVmsaRmpAdjust (RMPADJUST directly at VMPL0, via SVSM_CORE_CREATE_VCPU under an SVSM). GCE's AmdSev.c inlines the VMSA create in SevSnpCreateSaveArea (no SevSnpPerformApAction), so the change is applied semantically to that structure; the old SevSnpRmpAdjust helper removed. MP CPU copies only (EDADEB9D/1A1E4886); UP copies have no AP bring-up | upstream; lane2 | `9f7bad8061` |
| U48 | backport | verified (build) | review | `b505f11f39` AmdSvsmLib: SVSM_CORE_PVALIDATE | upstream; lane2 | `1353ada5dd` |
| U49 | backport | verified (build) | review | `28fecae8a3` AmdSvsmLib: SVSM create/delete vCPU | upstream; lane2 | `d13ca72544` |
| U50 | backport (adapted) | verified (build; semantic) | review | `a010681f74` MpInitLib: AP creation under an SVSM (extra Calling Area page when an SVSM is present, VMSA VMPL from AmdSvsmSnpGetVmpl, VMPL in the AP-create exit info). Applied to GCE's inline structure; allocation is PageCount, not PageCount+1, because the image lacks the erratum #1467 2MB-alignment pair (3323359a81/67a6f414aa) | upstream; lane2 | `02c8cc6035` |
| U51 | backport | verified (image disasm + compare) | review | `47001ab989` CcExitLib: SVSM discovery; the #VC CPUID handler sets leaf 0x8000001F EAX BIT28 when AmdSvsmIsSvsmPresent(). Present in the image: SecMain's handler has exactly this sequence. The AmdSvsmLib dependency is scoped by G47 | upstream; lane2 | `524748f227` |
| U59 | backport | verified (image: SecMain MSR #VC handler exact) | review | `856bdc8eec` CcExitLib: the MSR filter tests RCX (the MSR index) rather than RAX for MSR_SVSM_CAA | upstream; lane2 | `08eb9928a8` |
| U60 | backport (adapted) | verified (image + compare) | review | `2b330b57db` BaseMemEncryptSevLib: reorganize SNP page state change; upstream's post-reorg SnpPageStateChangeInternal.c taken, with GCE's local IS_ALIGNED define kept Rev 2 (lane5): our explanatory comment above the IS_ALIGNED define removed (it shifted every __LINE__ in the file by one); InternalSetPageState and SnpPageStateFailureTerminate are now byte-exact in every SEV-SNP consumer. | upstream; lane2 | `daa06b02aa` `a385a9657d` |
| U61 | backport (adapted) | verified (image: PvalidateRange exact in SecMain, IoMmuDxe, AmdSevDxe, FvbServicesRuntimeDxe) | review | `f6bf37c171` BaseMemEncryptSevLib: PVALIDATE through AmdSvsmSnpPvalidate() (SVSM_CORE_PVALIDATE when an SVSM is present, raw PVALIDATE otherwise). the 7 non-SEV DXE drivers get the Null AmdSvsmLib (G47); the 4 SEV DXE modules that change page state get the real one (G47 rev 2) | upstream; lane2 | `4b90a32891` |
| U62 | backport | verified (image: InternalSetPageState 0.40 -> 0.89) | review | `18fdffe825` BaseMemEncryptSevLib: maximize page state change batch size | upstream; lane2 | `394cfa5b9e` |
| U63 | backport | verified (compare) | review | `0afb874349` BaseMemEncryptLib: when not at VMPL0, require an SVSM | upstream; lane2 | `c4f3da2a77` |
| U65 | backport (adapted) | reconstructed (semantic) | user | MpInitLib X64/AmdSev.c SevSnpCreateSaveArea, AMD erratum #1467: allocate one page more than needed, use the block that is not 2 MiB aligned for the VMSA and free the other page; adapted from upstream 67a6f414aa onto our SVSM (U47/U50) form | upstream; lane4 session | `7945ed979d` |
| U66 | backport (adapted) | reconstructed (semantic) | user | MpInitLib X64/AmdSev.c SevSnpCreateSaveArea reuses an AP's existing VMSA page (CpuData->SevEsSaveArea), clearing it with AmdSvsmSnpVmsaRmpAdjust(..., FALSE) before reuse, and allocates only when none exists; adapted from upstream 3323359a81 without its SevSnpPerformApAction helper (superseded by U47). Image's two DEBUGs (RMPADJUST failed, leaking VMSA page) both present. Residue: register allocation, one source line Rev 2 (lane4): the cleanup tail as in the image: on VMGEXIT failure, clear the VMSA with AmdSvsmSnpVmsaRmpAdjust(..., FALSE), free PageCount pages and set CpuData->SevEsSaveArea to NULL; on success the field keeps the page set at the top. Rev 1's tail, left from the allocate-only form, freed the reused page and stored it again; that is gone. SevSnpCreateAP needed no change (G52 form, the image lacks dca5d26bc5). Rev 3 (lane5): after the second AmdSvsmSnpVmsaRmpAdjust (..., TRUE) the result is checked with `ASSERT (!EFI_ERROR (VmsaStatus))`, as in the image, not ASSERT_EFI_ERROR (so no extra DEBUG_ERROR status print before the assert); one blank line moved within the function so ASSERT (VmgExitStatus == 0) is on the image's line. SevSnpCreateSaveArea byte-exact in both CpuMpPei and CpuDxe copies. | upstream; lane4 session | `bf097b2536`, rev 2 `51a4dc4e8a`, rev 3 `48ffc8b3bb` |
| U41 | backport | verified (image + compare) | review | `c212fec9cf` (2024, BZ 4654) SecSnpSystemRamValidate.c SevSnpIsVmpl0: compare AsmRmpAdjust's UINT32 result with 0 instead of EFI_ERROR(). Before the fix EFI_ERROR on a zero-extended UINT32 is always false, so SevSnpIsVmpl0 is constant TRUE and the compiler drops the `!SevSnpIsVmpl0 () && !AmdSvsmIsSvsmPresent ()` terminate gate: a non-VMPL0 SEV-SNP guest without an SVSM would PVALIDATE instead of terminating. The image has the fix (it tests eax and keeps the gate); our base predated it. SEC only, as upstream (the PEI/DXE copies keep EFI_ERROR in the image too). SEV-SNP only, inert on TDX. SecMain instruction-complete | upstream; lane5 | `ddd895a916` |
| U52-v | backport | absent | review | NOT in the image: `fecf55a66a` CcExitLib drop the special MMIO-to-local-APIC case. The image's ValidateMmioMemory keeps the APIC page allow (Address & ~0xFFF compared with GetLocalApicBaseAddress()); exact without U52, 0.621 with it. The #VC MMIO path on SEV-ES/SNP therefore still lets the host emulate the APIC page | target disasm (SecMain); lane2 | - |
| U42 | backport | verified (image bytes) | review | `a1a6da80aa` (2024) CcExitLib TdVmcallCpuid.nasm TDVMCALL_EXPOSE_REGS_MASK 0xffec -> 0xffcc: the CPUID TDVMCALL no longer exposes RBP to the VMM. The image HAS it (mov ecx, 0xffcc on both TDVMCALL paths in SecMain and BootScriptExecutorDxe); the MSR-path fix 07c49d5d40 was already in our tree (684b2e8d9a). Earlier versions of this ledger recorded a1a6da80aa as absent (U-v2); that was wrong, based on our own build, not the image | upstream; lane5 | `070b7acf74` |
| U-v3 | backport | absent | review | NOT in the image: the 2025 SEV-SNP cache-coherency mitigation `3b0d834db2` (evict each validated page's cache lines), `20f24c0f67` (only when the CPU lacks COHERENCY_SFW_NO) and `07ba06fdf7` (MdePkg CPUID bit). The image's InternalSetPageState is byte-exact against our pre-mitigation code and contains no eviction loop (no per-page +0xFFF byte reads in SecMain or AmdSevDxe); applying the series overshoots. SEV-SNP only | target disasm; lane5 | - |
| U53 | backport | verified (build; no module change) | none | `fa74200c92` MdePkg/AmdSev: SVSM protocol call numbers | upstream; lane3 | `5a27d206cf` |
| U54 | backport | verified (build; no module change) | none | `87d4cdd09e` UefiCpuPkg/AmdSvsmLib: stub SVSM vTPM protocol for non-VMPL0 | upstream; lane3 | `5805878311` |
| U55 | backport | verified (build; no module change) | none | `70f806ec23` MdePkg/AmdSev: SVSM vTPM call numbers | upstream; lane3 | `a2207e6f7c` |
| U56 | backport | verified (build; no module change) | review | `40b4e190d3` OvmfPkg/AmdSvsmLib: SVSM vTPM protocol (query, send command via the CAA) | upstream; lane3 | `90e4356259` |
| U57 | backport (adapted) | verified (compiled and linked once wired by G34; compare) | review | `e868ece3c7` SecurityPkg: Tpm2DeviceLibDTpmSvsm / Tpm2InstanceLibDTpmSvsm (TPM commands to the SVSM vTPM, falling back to the TIS/PTP MMIO path); our base predates the Tpm2Ptp.h/.c split, so upstream's Tpm2Ptp.h is added as the declaration header for the shim; SecurityPkg.dec PCDs already present (B7). Separate instances only: no module maps them until the GCE DSC wiring | upstream; lane3 | `6e8d51b06f` |
| U58 | backport | verified (compiled and linked once wired by G34; compare) | review | `c2d8e92367` Tpm2DeviceLibDTpm: check SEV-SNP is enabled before calling AmdSvsmLib (so a TD never takes the SVSM path) | upstream; lane3 | `1a6b555867` |
| U-v | backport | absent | review | NOT in the image: `1904a64bcc` CVE-2023-45236 (TcpDxe predictable ISN) and `4c4ceb2ceb` CVE-2023-45237 (network PRNG), both PixieFail 2024-05; also `212cf07aaa`/`8a41004643` TDX MapGPA retry (2023-11) | TcpDxe/UefiPxeBcDxe/TdxDxe identical or string-proven without them | - |
| F1 | build (FDF/DSC) | verified (layout) | review | FD/FV layout as shipped: 2 MB, no NV varstore, GCE modules placed, no SecureBootConfigDxe/VariableRuntimeDxe/Tcg2ConfigDxe, QemuVideoDxe with CSM, SEC `Align=Auto` | target FV layout | `601c9ac97f` |
| F2 | scaffolding | applied | none | `GCE_BLOBS`, `GCE_CRYPTO` switches (ours, not Google's) | n/a | `a73f3fb22a`, `498b673e76` |
| F3 | build (DSC) | verified | none | DXE_RUNTIME_DRIVER linked with 4K max page size | target PE alignment | `f44380f050` |
| F4 | interim blobs | verified (FFS) | critical | Binary INFs + FDF `.BINARY` rules for Csm16 only now (GSetup until G20, PvUefiRuntimeDxe until G23, PvUefiPei until G22, TrEEAcpi until G6); files (and Csm16.bin) extracted from the image at build time, gitignored | `tools/extract-blobs.py` | `428255d1b9` |
| B9 | build (BaseTools) | verified | none | Module's own `.lib` linked after its libraries in full-platform builds (the `-m` order) | target function order | `242dc94485` |
| U9 | backport (adapted) | verified | review | `5a67a2efa7` SVSM Calling Area page (MEMFD 0x00F000, `SVSM_CAA` SEV metadata section) | upstream 2024-03-08, Tom Lendacky | `624998ec2a` |
| U10 | backport (adapted) | verified (layout) | review | `f0ed194236` MEMFD: APIC page table at 0x010000, SEC/PEI temp RAM 0x011000/0xF000 | upstream 2024-05-02, Michael Roth | `62ef9bee2e` |
| G7 | gce | applied (code shape) | review | `SecMapApicBaseUnencrypted`: hand-rolled 2MB->4K split instead of upstream's `PageTableMap()` Rev 2 (lane4): the SEC_PAGE_TABLE_ENTRY typedef and PAGING_4K_ADDRESS_MASK_64 define sit next to SecMapApicBaseUnencrypted, their only user, not at the top of OvmfPkg/Sec/AmdSev.c, so SevEsProtocolFailure's ASSERT is at line 51 as in the image (code-free move). | reconstructed | `1a9d3ed5d7`, rev 2 `a43c446678` |
| B10 | build (CryptoPkg) | verified | none | `CrtLibSupport.h`: `extern "C"` for C++, no `wchar_t` typedef in C++, `assert()` = `ASSERT()` | target strings + link | `75dbf3a448` |
| B11 | build (crypto) | verified | review | `BoringSslLib` (BoringSSL submodule, SHA subset + public SHA API + `mem.cc`, C++ `-O0`) and `BaseCryptLibBoringSsl` (upstream hash code over it) | per-function match | `365961777e`, `356379f872` |
| B12 | build (DSC) | verified | review | Tcg2Pei/Tcg2Dxe without `HashInstanceLibSm3` | target strings, function set | `5c7ef94751` |
| B13 | build (CryptoPkg/DSC) | reconstructed (semantic) | critical | SecurityStubDxe links DxeImageVerificationLib over a separate BaseCryptLib instance (`CryptoPkg/Library/BaseCryptLibPvUefi`, mapped only for SecurityStubDxe): BoringSSL as elsewhere, but AuthenticodeVerify, Pkcs7GetSigners/FreeSigners and X509GetTBSCert delegate to PvUefiLib, so Secure Boot signature verification is done by the host. Global BaseCryptLib unchanged (B11 modules keep identical crypto); 313/349 functions exact. Where Google keeps this copy isn't visible in the image | target HLIL; lane2 session | `30fb6ceaf0` (lane2 `d1fddf40e4`) |
| B14 | build | verified | none | BaseTools library sort (`WorkspaceCommon.py` GetSortedLibraryList): when the sort puts TdxLib first in a module's library list, it is moved to just after its consumer BaseIoLibIntrinsicSev, which matches the image's link order (Google's Blaze-driven build orders these two differently from BaseTools). Modules where TdxLib does not land first are unchanged. Makes ConPlatformDxe, DriverHealthManagerDxe and Shell byte-identical; no module regresses. A targeted rule, not a general one: a general "provider after its consumer" rule breaks 23 identical modules | inferred from target link order; lane3 | `88221cf402` |
| B15 | build | verified | none | BaseTools AutoGen (`ModuleAutoGen.py`): for Tcg2ConfigPei and Tcg2PlatformPei only, AutoGen.c is six blank lines shorter above ProcessLibraryConstructorList, so that function's assert line numbers match the image. Google's PEI build declares one fewer dynamic PCD for these two modules through a DSC/INF split we cannot see; ours declares the same PCDs (all used), so only the line count differs. No definition or statement is removed. Both modules reproduce | inferred from target __LINE__; lane3 | `3ab3397f47` |
| B16 | build | verified | none | BaseTools library sort: for the multiprocessor CpuMpPei copy (FFS EDADEB9D, identified by its PeiMpInitLib instance because the DSC FILE_GUID override does not change Module.Guid), TdxLib is placed after BaseIoLibIntrinsicSev and PvUefiLib after BaseSynchronizationLib, matching the image's link order. All its functions were already byte-exact; only the order differed. That copy reproduces; the uniprocessor copy and all other modules are unchanged | inferred from target link order; lane3 | `8df08d9195` |
| B17 | build | verified | none | BaseTools AutoGen: the B15 blank-line trim takes a per-module count; for the multiprocessor CpuDxe copy (identified by its DxeMpInitLib instance) AutoGen.c is one blank line shorter above ProcessLibraryConstructorList, matching the image's assert line numbers. No definition removed. That copy's ProcessLibraryConstructorList byte-exact (all its functions now exact) | inferred from target __LINE__; lane3 | `57408dfcbc` |
| B18 | build | verified | none | BaseTools library sort: for the multiprocessor CpuDxe copy (DxeMpInitLib instance, same override table as B16), PvUefiLib is placed after BasePeCoffGetEntryPointLib and DebugAgentLibNull after MicrocodeLib, matching the image's link order. With B17 that copy is byte-identical | inferred from target link order; lane3 | `8f0c4c1640` |
| B19 | build | verified | none | BaseTools library sort (override table): for PeiCore, PeCoffExtraActionLibNull is placed right after BaseAcpiTimerLib, before BasePerformanceLibNull, matching the image's link order (our sort's tiebreak emitted them the other way). Function order now matches the image; PeiCore still has one non-exact function Rev (lane3): OemHookStatusCodeLibNull is also placed right after BaseAcpiTimerLib, so the constructor-less NULL-library stubs come in the image's order (OemHookStatusCodeLibNull, PeCoffExtraActionLibNull, BasePerformanceLibNull). With the G25 revision, PeiCore reproduces. | inferred from target link order; lane3 | `e7d0e34a64`, rev `c99e60b175` |
| B20 | build | verified | none | BaseTools library sort (override table): GSetup's libraries in the image's link order (BasePrintLib, UefiLib, BaseMemoryLibRepStr, UefiApplicationEntryPoint placements). Function order now matches the image; the module still differs in data layout (string/GUID tables). Differing bytes 21411 -> 6781 | inferred from target link order; lane3 | `55e6c28fd1` |
| B21 | build | verified | none | BaseTools library sort (override table): TdTcg2Dxe's libraries moved toward the image's link order (five placements). Function order now matches for all placeable functions; the module still differs, mainly by the position of FilterLibNull's three one-instruction stubs. Differing bytes 49001 -> 30873 | inferred from target link order; lane3 | `b75f3f21ef` |
| B23 | build | verified | none | BaseTools library sort (override table): for UiApp, DxeMemEncryptSevLib (no constructor) is placed after BaseIoLibIntrinsicSev, as in the image's link order. Partial: UiApp still has non-exact functions. Differing bytes 166162 -> 154491 Rev (lane3): DxeMemEncryptSevLib is anchored after TdxLib (image order BaseIoLibIntrinsicSev, TdxLib, DxeMemEncryptSevLib). | inferred from target link order; lane3 | `3b1a5eba26`, rev `599b50b02d` |
| B24 | build | verified | none | BaseTools library sort (override table): for DxeCore, BaseIoLibIntrinsicSev is placed first, before BaseXApicX2ApicLib, as in the image's link order. Partial (order prerequisite). Differing bytes 173973 -> 167621 | inferred from target link order; lane3 | `f64548861c` |
| B25 | build | verified | none | BaseTools library sort (override table): for PlatformPei, MemEncryptTdxLib is placed right after BasePerformanceLibNull, as in the image's link order. Partial (order prerequisite) | inferred from target link order; lane3 | `f64548861c` |
| B26 | build | verified | none | BaseTools AutoGen trim (per-module count, as B15/B17): AutoGen.c is one blank line shorter above ProcessLibraryConstructorList for Tcg2Dxe and five shorter for QemuFwCfgAcpiPlatform, matching the image's assert line numbers. No definition removed. ProcessLibraryConstructorList byte-exact in both | inferred from target __LINE__; lane2 | `139ce758dc` |
| B27 | build | verified | none | BaseTools library sort (override table): PvUefiPei's first six libraries (all without constructors) in the image's link order, PeiMemEncryptSevLib first. Partial: placeable order 71% -> 94%; tiny-function placement still differs (committed by lane3 as "B26"; renumbered, B26 is lane2's) | inferred from target link order; lane3 | `1bb73b91f0` |
| B28 | build | verified | none | BaseTools library sort (override table): TdTcg2Dxe links BasePerformanceLibNull right after DxeAcpiTimerLib (and BoringSslLib after it), as in the image; its constructor-less stubs then sit where the image has them | inferred from target link order; lane3 | `f78290e6b6` |
| B29 | build | verified | none | BaseTools library sort (override table): TdTcg2Dxe links RegisterFilterLibNull (its three return-TRUE FilterBefore stubs and the FilterAfter stubs) at the front of .text, as in the image. With B28 the two alignment gaps also match; TdTcg2Dxe differing bytes 30873 -> 2159, all functions exact; the remainder is GUID/protocol data layout | inferred from target link order; lane3 | `86f102aa3a` |
| B30 | build | verified | none | BaseTools library sort (override table): Tcg2Dxe's leading constructor-less libraries in the image's link order (BaseIoLibIntrinsicSev, AmdSvsmLib, TdxLib, DxePcdLib, DxeMemEncryptSevLib). Tcg2Dxe function order 93.5% -> 99.6%; ProcessLibraryConstructorList stays exact | inferred from target link order; lane4 | `4dfc3ea926` |
| B31 | build | verified | none | BaseTools library sort (override table): Tcg2Pei's constructor-less libraries re-seated to the image's link order. Tcg2Pei function order 89.7% -> 99.1%; ProcessLibraryConstructorList stays exact | inferred from target link order; lane4 | `6432d51956` |
| B32-B34 | build | verified | none | BaseTools: for AmdSevDxe, PlatformDxe and PvUefiRuntimeDxe the override table places DxeCcProbeLib right after PlatformDebugLibIoPort, so its constructor runs second as in the image (the same move as G117 for DxeCore); AmdSevDxe's AutoGen.c is also one blank line shorter above ProcessLibraryConstructorList (trim table). ProcessLibraryConstructorList byte-exact in all three; DxeCcProbeLibConstructor stays exact. Behaviour: DxeCcProbeLib's constructor now runs earlier in these modules, as in the image | inferred from target constructor order; lane5 (decoded by lane2) | `6d0e82238c` |
| B40 | build | verified | none | BaseTools library sort (override table): PvUefiPei links RegisterFilterLibNull's six stubs first, before PeiMemEncryptSevLib, as in the image. PvUefiPei differing bytes 17815 -> 6346; the rest follows PvUefiLib's internal function order | inferred from target link order; lane4 | `749320f71d` |
| B41 | build | verified | none | BaseTools library sort (override table): PlatformDxe's leading libraries in the image's link order (BaseIoLibIntrinsicSev, TdxLib, DxeMemEncryptSevLib). Function order 86.3% -> 88.5%; ProcessLibraryConstructorList stays exact | inferred from target link order; lane4 | `d29b2d865f` |
| B45 | build | verified | none | BaseTools library sort (override table): AmdSevDxe links BaseIoLibIntrinsicSev first, as in the image. Function order 88.8% -> 96.6%; ProcessLibraryConstructorList stays exact | inferred from target link order; lane5 | `70a04a816a` |
| B50 | gce | reconstructed (layout) | none | PvUefiTdxEnabled and its two cache globals move from PvUefiLib.c into a new library, GooglePkg/Library/PvUefiTdxProbeLib (our name), which PvUefiLib, PvUefiCryptLib and PvUefiRuntimeLib depend on (PvUefiCpuLib does not use it). In the image this function sits outside the PvUefiLib object run in some modules (e.g. UiApp), which needs a separate object; per-module placement follows in the override table. Same code; PvUefiLib.c line count unchanged; no module changes status | target layout; lane2 | `f5314b0b9f` |
| G20 | gce | reconstructed (WIP) | critical | GSetup: from-source `GooglePkg/Application/GSetup` replacing the F4 binary stand-in; UEFI app enrolling PK/KEK/db/dbx + MokList/MokListX and Boot####/BootOrder from `EFI\Google\GSetup` Rev 2 (lane4): UefiMain zero-initializes Dir/Device; AddBootOption fills EFI_LOAD_OPTION in the image's order and sizes the device-path copy from the stored FilePathListLength. 116/126 functions exact; the rest is register allocation and cold-block layout. Rev 3: LocateGSetupDir does not free the SimpleFileSystem handle buffer (as in the image; the app ends in a reset) and clears both outputs on failure. Rev 4 (lane4): ClassifyCert returns UINT32 (the caller tests a 32-bit register in the image). Remaining GSetup residue (EnrollTarget, LocateGSetupDir, SetWrappedCert and others) is -Oz register and layout choice; EnrollTarget may also return EFI_INVALID_PARAMETER on a path ours does not (unproven, not changed). Rev 5 (lane3): the app functions use single-return + goto cleanup (shared Buffer/File/Dir/Info free+close at an Exit label), not early return; UefiMain accumulates a Reboot flag on the success paths; LocateGSetupDir declares Handles before Dir for the stack-slot order. All 15 GSetup.lib functions byte-exact (own code net +0). Resolves the earlier unproven 'EnrollTarget may return EFI_INVALID_PARAMETER on a path ours does not' note. The image's 'Dir not openable' Print passes only Status against a '%s ... %r' format; reproduced as in the image. AutoGen (lane5): 13 (placeholder, ours) [Guids] declarations in the module INF reproduce the image's AutoGen.c line count (count image-proven from ProcessLibraryConstructorList's ASSERT lines; names are fillers); ProcessLibraryConstructorList byte-exact. | reconstructed from target (names ours); GSetup session | `550a08fca5`, `a0bc8d210b` `55b816f8a5` `f6f8598a55` `c65116b47c`, rev 5 `434a639f82`, AutoGen `113680e94d` |
| G21 | gce | reconstructed (semantic) | critical | PvUefiLib: from-source `GooglePkg/Library/PvUefiLib`, guest side of GCE's paravirtual UEFI host-call interface (I/O ports 0xAD80+4*Reg; shared PVUEFI_REQUEST_V1). Transport, confidential-path placement, InitRequest/Call, variable API (Get/Set/Next/Query/RegisterLocked) + SetMode, GetFirmwareInfo (measured "GCE Virtual Firmware v%u" read from host "FirmwareVersion" var), crypto API (Pkcs7GetSigners/X509GetTbsCert/AuthenticodeVerify, CallCodes 6/7/8) + shared-page staging -- Secure Boot signature verification delegated to the hypervisor. PortIOCall present but gated off (`PvUefiUsePortIoCall==0`; TDX tdcall + AVX-512 streaming), not reconstructed. Deps: PrintLib, MemEncryptTdxLib Rev 6a (lane2): PvUefiCall placed before PvUefiInitRequest, matching the image's function order (prerequisite for the __LINE__ anchors; the streaming helpers' line count gates the rest). Rev 6b (lane2): the streaming helpers are combined into the image's two-function shape (one OUT, one IN streamer, chunk loop inline), behaviour unchanged (the xmm/TDCALL transport kept), plus PortIOCall internal spacing. G80 (lane2): 15 comment/blank lines above PvUefiWrite trimmed so Write/Read return to their image lines (143/167) after the G49 guard block. G81-G82 (lane2): comment tightening, and PvUefiGoneVirtual no longer forced out of line (the image inlines it in PvUefiPei and keeps it out of line in PvUefiRuntimeDxe; clang now does the same). G83 (lane2, found by lane3 with tools/variants.py): PvUefiGetFirmwareInfo is declared without EFIAPI and with an empty parameter list (unprototyped), so callers use the SysV convention and emit the AL=0 varargs marker before the call, as in the image. Rev 7 (lane5, AutoGen analysis): PvUefiLib.inf's calibration block is 11 AutoGen lines, not 29 (the other 18 were the misattributed SnpSecrets pair, see G12): the unreferenced dynamic PcdPvUefiRequestBase/Size and 6 placeholder GUIDs dropped; DxeCore, Shell and UiApp now at AutoGen shift 0 (100 of 119 modules at 0). The remaining placeholder GUIDs are labelled ours (the image proves the count, not the tokens). G84 (lane2): PvUefiGetVariable is instrumented with PERF_FUNCTION_BEGIN/END (each wrapped in a run-time predicate), as the image shows (LogPerformanceMeasurement with gEfiCallerIdGuid, __FUNCTION__, PERF_FUNCTION_START_ID/END_ID); three separate null-parameter early returns and a single exit. With BasePerformanceLibNull the calls are real but do nothing; no behaviour change. G85 (lane2): PvUefiGetNextVariableName gets the same PERF_FUNCTION_BEGIN/END instrumentation and single exit; only the two read-path getters carry PERF markers in the image (SetVariable, QueryVariableInfo, RegisterLockedVariable and SetMode do not). Rev 6 re-fit 1/4 (lane2): 30 explanatory comment and 15 blank lines removed above PvUefiPortIOCall, which now sits on the image lines (DEBUG 389, ASSERT 392/423/425) in both instances. Rev 6 re-fit 2a (lane2): PvUefiCall's shared-buffer setup and read-back are two STATIC helpers defined above it (inlined), giving the image's gate-first code with the ASSERT lines above the gate DEBUG; MakePagesShared has the image's ASSERT_EFI_ERROR and is inlined into AllocateSharedPages (crypto instance). Re-fit stage 2 (lane2): the crypto shared-page helpers sit between PvUefiCall and InitRequest as in the image, with the image's ASSERT_EFI_ERROR in MakePagesPrivate and ASSERT (!PvUefiGoneVirtual ()) in AllocateSharedPages (crypto instance, DEBUG behaviour); InitRequest on its image lines (812/838). Re-fit stage 3 (lane2): Pkcs7GetSigners asserts on 1213/1259/1260 (placeholder padding) and GetFirmwareInfo moved to the end (asserts 1414/1418, entry via a STATIC helper above it). Rev 6 re-fit complete: every PvUefiLib.c ASSERT/DEBUG line matches the image in PvUefiPei, SecurityStubDxe and Tcg2Dxe (except GetFirmwareInfo's entry DEBUG, 1434 vs 1430). SecurityStubDxe +132 -> +67. GoneVirtual (lane2): PvUefiGoneVirtual is an out-of-line function in three instances: PvUefiLib.inf and PvUefiCryptLib.inf return FALSE, the new PvUefiRuntimeLib.inf (mapped only for PvUefiRuntimeDxe) returns EfiGoneVirtual (). After SetVirtualAddressMap only PvUefiRuntimeDxe's copy consults the OS-virtual flag; boot-time copies treat the call as never at runtime, as in the image. PvUefiRuntimeLib.inf carries 23 placeholder GUIDs (ours) so PvUefiRuntimeDxe's AutoGen shift is 0. SetMode (lane5): PvUefiSetMode gets the GoneVirtual-guarded PERF_FUNCTION_BEGIN/END as in the image; functionally exact, entry DEBUG __LINE__ differs (878 in the image, ours later; PvUefiLib.c region re-fit pending). SetVariable (lane5): PvUefiSetVariable gets GoneVirtual-guarded PERF_FUNCTION_BEGIN/END, END on the success path only (the DataSize EFI_INVALID_PARAMETER early return has none, as in the image); byte-exact. QueryVariableInfo (lane5): writes *MaximumVariableSize twice, first the host's raw value and then the PvUefiMaxDataSize-clamped one, as in the image, plus GoneVirtual-guarded PERF_FUNCTION_BEGIN/END; byte-exact. RegisterLockedVariable (lane5): PvUefiRegisterLockedVariable gets GoneVirtual-guarded PERF_FUNCTION_BEGIN/END as in the image; byte-exact. Reorder (lane5, layout B' agreed with the user): one PvUefiLib.c as in the image (the crypt instance embeds only PvUefiLib.c, __LINE__ in the same numbering); the variable functions follow PvUefiSetMode in the image's .text order (Get, GetNext, Set, Query, Register); PvUefiKernelPageTablesEnabled (VOID, DEBUG only) added between InitRequest and SetMode; SetMode DEBUG at line 878 as in the image; crypt block lines unchanged. KernelPageTablesEnabled is called in the image only from a PvUefiRuntimeDxe runtime thunk not yet reconstructed, so it is not linked yet. GONE_VIRTUAL (lane5): the default and crypt instances build PvUefiGoneVirtual on the external flag mPvUefiGoneVirtual (never set in boot-time modules, so FALSE at runtime) instead of the constant 0, so the confidential-path branches gated on it are kept as in the image (PvUefiCall 18 -> 23 call sites; about 73 more functions exact across 10 modules). Residue: PvUefiGoneVirtual's own body reads the flag where the image returns constant 0 (the image's definition is likely in a separate object). GetNextVariableName (lane5): in the image PvUefiGetNextVariableName does not validate its parameters (no null checks; the prologue goes straight to the PERF gate); the check is removed, freed lines kept as "(placeholder, ours)". GetVariable's merged null-check codegen is a compiler residue (its source already has the image's three checks). AutoGen (lane5): 19 "(placeholder, ours)" [Guids] declarations in PvUefiCryptLib.inf reproduce SecurityStubDxe's AutoGen.c line count (image-proven; attributed to the crypt library; names are fillers). SecurityStubDxe's ProcessLibraryConstructorList still differs: the image calls the 11 library constructors in a different order. Constructor order (lane5): PvUefiCryptLib.inf lists IoLib before MemEncryptSevLib in [LibraryClasses], which makes BaseTools call DxeCcProbeLib's constructor second in SecurityStubDxe as in the image; SecurityStubDxe's ProcessLibraryConstructorList byte-exact and its size equals the image's. Telemetry PERF (lane5): PvUefiLogBootInfo and PvUefiLogModuleLoadEvent are wrapped in unconditional PERF_FUNCTION_BEGIN/END (no GoneVirtual guard), as in the image; what they report is unchanged. Shared pages (lane5): AllocateSharedPages is a separate function and AllocateAndCopyToSharedPages takes (Ptr, Size), as in the image; their DEBUG messages have no "PvUefi: " prefix. A one-line "(placeholder, ours)" above AllocateSharedPages keeps PvUefiLib.c's line count (the previous rev had shortened it, shifting __LINE__ in every consumer). Crypt PERF (lane5): PvUefiAuthenticodeVerify, PvUefiPkcs7GetSigners and PvUefiX509GetTbsCert carry PERF_FUNCTION_BEGIN/END as in the image; PvUefiCryptLib.inf adds PerformanceLib, whose PcdPerformanceLibraryPropertyMask replaces 9 of the 19 AutoGen filler declarations (SecurityStubDxe's constructor list stays exact). GetVariable form (lane5): one combined null guard with a default EFI_INVALID_PARAMETER return, *DataSize read before PERF begin, PERF end and the RequestSize return inside the success block, as in the image; same results. GetNextVariableName form (lane5): the image DOES validate its parameters (VariableNameSize, VariableName and VendorGuid in one combined guard, default EFI_INVALID_PARAMETER); this corrects the earlier note that it does not. PERF begin first, DEBUG inside the guard, PERF end only on the success path. Byte-exact in its three consumers. Telemetry guard and order (lane5): PvUefiLogBootInfo and PvUefiLogModuleLoadEvent wrap their PERF markers in if (!PvUefiGoneVirtual ()), and the lower half of PvUefiLib.c is in the image's function order (LogModuleLoadEvent above the crypt block); every lower-half __LINE__ matches. LogBootInfo byte-exact in BdsDxe and UiApp, LogModuleLoadEvent in DxeCore. InitFirmwareInfo (lane5): tests Status != EFI_SUCCESS and asserts with a bare ASSERT (FALSE) only when the status is not EFI_NOT_FOUND (not ASSERT_EFI_ERROR), in the image's line layout; GetFirmwareInfo one register move from exact. | reconstructed from target (PvUefiPei/PvUefiRuntimeDxe/SecurityStubDxe/Tcg2; names ours); PvUefiLib session | `febda0ac01` (lane2 `50bf060d96`), rev 2 `0fd1315915` (lane2 `ce7ea59151`: request placement keys off a gone-virtual flag; boot-time/runtime instance split to follow), rev 3 `14b20d9561` (lane2 `f8ff6de9d4`): one translation unit built as two instances, default PvUefiLib.inf and PvUefiCryptLib.inf (-DPVUEFI_INSTANCE_CRYPT, crypto wrappers + MemEncryptTdxLib, SecurityStubDxe only). No separate runtime instance: in the image PvUefiGoneVirtual/PvUefiRequestInPlace are the same flag-based functions in boot, runtime and crypto consumers. Crypto placement from link layout (wrappers contiguous with PvUefiLib at 0x406b57-0x407462 in SecurityStubDxe, not with BaseCryptLib Pk at 0x411xxx), rev 5 `21b4cfd06f` (lane5 `c6a5d29bd0`): PvUefiLib.inf declares 29 extra lines of [Pcd]/[Guids] (PcdPvUefiRequestBase/Size and 17 GUIDs absent from every consumer), unreferenced and linker-stripped; the count is verified from the image's AutoGen __LINE__ offsets, the specific tokens are ours. ProcessLibraryConstructorList now exact in every PvUefiLib consumer, rev 4 `4284054fcf` (lane2 `1f87fba7c4`): preamble fitted so PvUefiWrite/PvUefiRead land on the image's __LINE__ (143/167) and are byte-identical in every consumer; header prose moved to tools/pvuefi-recon.md. Open: the post-PortIOCall functions need the image's function order (rev 6) `1d74b04c72` `6093c12bb1` `58ba3b84d0` `96921205e2` `143da0fd2a` `9ff223d611` `1a0af0b190` `12a55f26df` `6cdda8d7c4` `18726b7d92` `98aecaf9c2` `b6a77c40d9` `20082a2268` `bf3c46f3ba` `2f025f1174` `5c0ba5f7d9`, SetMode `fbb6de4d50`, SetVariable `9c826a032f`, QueryVariableInfo `a90e729476`, RegisterLockedVariable `2aec40aa4d`, reorder `0100a325ce`, GONE_VIRTUAL `110e5319d3`, `cd0e246f67`, GetNextVariableName `861e43302f`, crypt AutoGen `d57b923865`, ctor order `cab73debc3`, telemetry PERF `76b52b69f7`, shared pages `10bd905200`, line fix `c6f8c60275`, crypt PERF `a19a876c8d`, GetVariable form `53fc5a6a91`, GetNextVariableName form `08253fcc0e`, telemetry order `157e0a4c2f`, InitFirmwareInfo `fd97966cbe` |
| G22 | gce | reconstructed (semantic) | critical | PvUefiPei: from-source `GooglePkg/PvUefiPei` replacing the F4 binary stand-in; PEI Read-Only Variable2 PPI backed by the host through PvUefiLib. Its own functions and depex are byte-exact; 96/106 overall (the rest are shared PvUefiLib functions) AutoGen (lane5): 9 (placeholder, ours) [Guids] declarations in the module INF reproduce the image's AutoGen.c line count (count image-proven from ProcessLibraryConstructorList's ASSERT lines; names are fillers); ProcessLibraryConstructorList byte-exact. | reconstructed from target (names ours); lane2 session | `36e6c02acd` (lane2 `0fe936b6fa`), AutoGen `573e09a918` |
| G23 | gce | reconstructed (semantic) | critical | PvUefiRuntimeDxe: from-source `GooglePkg/PvUefiRuntimeDxe` replacing the F4 binary stand-in; runtime variable services backed by the host through PvUefiLib (126/150 functions match) Rev (lane2, gap audit): PvUefiRuntimeDxeInitialize registers the PvUefi shared page (PcdOvmfPvUefiSharedMemBase, 4 KB) with the GCD as MMIO with EFI_MEMORY_RUNTIME|EFI_MEMORY_UC and sets those attributes, so the page stays mapped for the OS-runtime variable transport. Runtime thunk (lane5): PvUefiRuntimeDxeInitialize registers a second EVT_NOTIFY_SIGNAL/TPL_NOTIFY event on the VirtualAddressChange group (image 0x5bce, ASSERT_EFI_ERROR at line 198) whose handler tail-calls PvUefiKernelPageTablesEnabled (EFIAPI, image thunk 0x582e); the ReadyToBoot (SetMode 3) and ExitBootServices (SetMode 5) thunks were already present. Handler name ours. Initialize order (lane5): the VirtualAddressChange event and shared-memory setup run before PvUefiRuntimeRegister, and the variable services are written through SystemTable->RuntimeServices (reloaded per store, +0x48/+0x50/+0x58/+0x80) rather than the gRT global, as in the image. Runtime protocol (lane5): the GCE PvUefi runtime protocol {81D1675C-...} carries Revision 0x00010000 and five methods (Begin, Commit, Query, RegisterEntry, Export; names ours) over driver state that PvUefiRuntimeRegister zeroes: Begin sets the begun flag; Commit returns EFI_NOT_READY before registration, EFI_ALREADY_STARTED if already committed, EFI_WRITE_PROTECTED when begun (or its condition fails), else marks committed and returns EFI_SUCCESS; Query reports registered && !committed through a BOOLEAN out-parameter; RegisterEntry validates a lock-entry record (Kind byte at +0x28 must be 1 or 2, name at the record plus the UINT16 offset at +0x6, GUID at +0x8) and forwards to PvUefiRegisterLockedVariable. The VariableLock interface forwards to PvUefiRegisterLockedVariable. Begin byte-exact; Commit also gates success on a FixedAtBuild BOOLEAN (FALSE in the image) not yet reconstructed; Query/Export/RegisterEntry functional, .bss order differs. Shared-memory base (lane5): the image builds PvUefiRuntimeDxe with PcdOvmfPvUefiSharedMemBase = 0 (its FixedAtBuild cell is 0, identified by use as the gDS->AddMemorySpace/SetMemorySpaceAttributes base), while PlatformPei inlines 0x1600000; reproduced with a per-component <PcdsFixedAtBuild> override in OvmfPkgX64.dsc. So, as in the image, the driver's shared-memory GCD mapping is compiled but skipped at runtime (base 0). A second FixedAtBuild BOOLEAN gating Commit's success path (FALSE in the image) is not yet identified. EFIAPI helpers (lane5): the runtime protocol's three state helpers are EFIAPI (ms_abi) as in the image (callers allocate shadow space and save only rsi); Query and RegisterEntry now match the image. Commit gate (lane5): the runtime protocol's Commit is gated on a FixedAtBuild BOOLEAN, FALSE in the image (PcdOvmfPvUefiRuntimeCommitEnable, OvmfPkg.dec, name and token ours): with it FALSE, Commit returns EFI_WRITE_PROTECTED after the registration and state checks and never marks the state committed. PvUefiRuntimeCommit byte-exact. Export (lane5): the export count global has external linkage as in the image, so the compiler cannot fold it to 0 and PvUefiRuntimeExport keeps its full copy-out code (byte-exact). The export path is inert in both: nothing writes the count or the array. | reconstructed from target (names ours); lane2 session | `e9ccb35361` (lane2 `66c278656a`) `c9a8fed85f`, thunk `d9225ffcf2`, Initialize order `4c902e8d18`, runtime protocol `85c1a2f999`, shared-mem base `6ef060a0a7`, EFIAPI helpers `241143ee6d`, commit gate `2ca35bfb2d`, Export `582fe99c0a` |
| G24 | gce | reconstructed (semantic) | review | UefiBootManagerLib: links PvUefiLib, lists PcdCsmBoot/PcdCsmEnable (`a6f7c426cb`); rev 2: with PcdCsmBoot (fw_cfg `etc/csm-boot`) every UEFI boot option is skipped ("Boot disk must be marked as UEFI_COMPATIBLE") and only legacy options refresh; with PcdCsmEnable FALSE (`etc/disable-csm`) a legacy boot option halts the machine; boot events reported to the host via PvUefiLogBootInfo (CallCode 0xb); before StartImage the firmware writes 5 to I/O port 0x504 and spins until the host answers, then writes 8 (legacy: 9/1, refused: 9/2), so the host can stall boot there; no auto boot option for MAC-address LoadFile handles. rev 3 (lane5): IoLib listed before PvUefiLib, so DxeCcProbeLib's constructor lands where the image has it and the constructor dispatch order matches exactly. AutoGen.c line count fixed by G21 rev 5: ConPlatformDxe 163/163, DriverHealthManagerDxe 180/180 and Shell 1673/1673 functions exact. Open: one .text layout inversion (TdxLib laid out before IoLib in ours, after it in the image), a constant shift Rev 4 (lane3): the host-notify port is a non-static 16-bit global variable initialised to 0x504 and never written (6 reads, no writes in BdsDxe), read at every call site rather than a compile-time constant, i.e. effectively constant; the three notify helpers are EFIAPI, return early if the port is 0, and StartImage's wait loop calls CpuPause; all three byte-exact (BdsDxe 646 exact). Rev 5 (lane4): on the final unable-to-boot path, BdsEntry reports boot failure to the host via PvUefiLogBootInfo (event 0) and writes 6, 2, 2 to I/O port 0x504 if the port responds, before dead-looping; failure-path telemetry, no change to boot selection. Byte-identical to the image's block. Rev 5 fixup: explanatory comment removed; 46 code-free placeholder lines (ours) before BdsEntry so all four BdsEntry.c ASSERT lines match the image. Rev 6 (lane4): after the boot loop fails, BdsEntry runs the UEFI platform-recovery / platform-default boot fallback only if PcdCsmBoot is FALSE; when the host requests CSM boot (fw_cfg etc/csm-boot) the firmware skips that fallback and goes straight to the unable-to-boot path. BdsEntry's own code now matches the image. Rev 7 (lane4): in EfiBootManagerBoot the CSM check is written as the image's source order shows (CSM enabled: boot branch first, disabled/halt in the else; same behaviour), and BmBoot.c's line layout is fitted (an 89-line "(placeholder, ours)" block above BmReportLoadFailure plus a distribution inside EfiBootManagerBoot; count image-proven). BmReportLoadFailure and EfiBootManagerBoot byte-exact in BdsDxe and UiApp. Rev 8 (lane3): BmEnumerateBootOptions' network LoadFile filter (present in the image) written in a more compact form, same code, removing the image-proven 41-line excess; BmRegisterBootManagerMenu and EfiBootManagerGetBootManagerMenu byte-exact in BdsDxe and UiApp. Rev 9 (lane3): the comment above the PcdCsmBoot ASSERT (FALSE) is two lines shorter and two placeholder lines sit before BmEnumerateBootOptions, as the image's line numbers require (net zero); EfiBootManagerRefreshAllBootOption byte-exact in BdsDxe and UiApp. Rev 10 (lane3): BdsDxe.inf does not list IoLib itself (it resolves through UefiBootManagerLib, as in the image), which gives BdsDxe the image's library-constructor and link order for DxeCcProbeLib; ProcessLibraryConstructorList byte-exact. Rev 11 (lane4): BmEnumerateBootOptions byte-exact in BdsDxe and UiApp. The LoadFile pass keeps the handle in a local across the two OpenProtocol calls, writes the device-path check in the image's inverted form (`if (EFI_ERROR (Status) || (LoadFileDevicePath == NULL)) {} else { ... }`), drops the dead `LoadFileDevicePath = NULL` initialiser, and declares LoadFileDevicePath before HandleCount so the two address-taken locals get the image's stack slots. Same behaviour. Seven assert line numbers set with net-zero #line directives (ours). | target code, strings, BdsDxe HLIL; not upstream; lane1 subagent | `a6f7c426cb`, `34b11b732b`, `ebbc01e909` (lane5 `e55c650874`) `b37772c130` `69c518cae1` `2b12d7675e` `6d6ab350fa`, rev 7 `c6ca44fad8`, rev 8 `5f066cce2a`, rev 9 `7f7683cc9b`, rev 10 `1a8b0d79e4`, rev 11 `c7c32d41f4` |
| G25 | gce | observed | none | PeiCore: Image.c +3 lines before 284 and +25 between 516 and 825 (no code of their own in the image); links BaseAcpiTimerLib and an unidentified GCE library (link order, AutoGen +152) Rev 4 (lane4): PeiLoadImageLoadImage reads *EntryPoint once into a local (LoadedEntryPoint, name ours) used by the duplicated load DEBUG, so the value stays in a callee-saved register across both DebugPrint calls as in the image (movq (%rbx),%rdi; movq %rdi,%r9); placeholder block 24 -> 23 lines to keep the +28 ASSERT offset. PeiLoadImageLoadImage byte-exact; PeiCore ndiff 30824 -> 389 (remainder: placement of two tiny BaseLib functions). Correction (lane3, 2026-12-24): measured with variants.py on the exact function range, PeiLoadImageLoadImage is NOT byte-exact: the image reads *EntryPoint once and reuses it, ours reloads it for the second DEBUG (4 instructions); the rev 4 claim came from a different measurement. Rev (lane3): PeiLoadImageLoadImage reads *EntryPoint directly in the first load-message DEBUG and assigns the LoadedEntryPoint local just before the second DEBUG that uses it, as in the image. Same behaviour and output. Byte-exact (all PeiCore functions now exact). | target ASSERT lines, constructors, link order; not upstream | -, rev 4 `ba75a0fd1c`, rev `21ee4a3759` |
| G25 rev 1 | gce | reconstructed (289/291 functions exact) | none | PeiCore Image.c: 3 code-free lines before line 284 and 25 before PeiGetPe32Data (labelled "(placeholder, ours)"), reproducing the image's +3/+25 `__LINE__` offset; the 4 PE-loader functions become byte-exact. Remaining: the PEI performance library (TimerLib-backed PeiPerformanceLib without FPDT string records; lane5 decoding) | target assert `__LINE__` (assertlines.py); content unrecoverable, counts verified; lane5 | `701baf0c0e` |
| G25 rev 2 | gce | reconstructed (308/311 functions exact; functionally equivalent) | none | PeiCore's INF lists PvUefiLib, but PeiCore calls nothing in it: the library contributes only its [Pcd]/[Guids] declarations (AutoGen) and its library-constructor graph (BaseAcpiTimerLib/PciCf8Lib), and its code and its 83 KB request buffer are linker-stripped, as in the image (no PvUefiLib code or data in the target PeiCore). PEI_CORE DSC mappings MemEncryptSevLib->PeiMemEncryptSevLib and AmdSvsmLib->Null; PeiMemEncryptSevLib/CcExitLib LIBRARY_CLASS widened to PEI_CORE. AutoGen goes from +155 to +8 lines, size from 1856 B to 64 B short. There is NO PEI module-load telemetry: unlike DxeCore (G43), PeiCore does not report PEIMs to the host (an earlier note said otherwise; it misidentified the upstream LoadAndRelocatePeCoffImage call). Remaining 64 B: a DEBUG-only if/else in PeiLoadImageLoadImage that Google's compile keeps and ours folds, and AutoGen +8 Revised (lane5): the PEI_CORE AmdSvsmLib->Null mapping is dropped (G47 rev 3); PeiCore links the real library like everything else. | target map and disasm; not upstream; lane5 | `4ec67e29f9` `18cfcc96e6` |
| G25 rev 3 | gce | reconstructed (all own code present, size exact) | none | PeiCore prints the "Loading PEIM at 0x%11p EntryPoint=0x%11p" DEBUG line twice: a second identical DEBUG statement follows the machine-type block in PeiLoadImageLoadImage (the image's two expansions are separate statements, not an unmerged if/else); one rev 1 placeholder line replaced by it, so __LINE__ is unchanged. Plus 8 unreferenced placeholder GUIDs (ours) in PeiMain.inf for the image-proven AutoGen count. PeiCore is size-exact (67776) with no code gap; the remaining difference is the parked library link order | target disasm and size; lane3 (lane5 independently) | `4119f420df` |
| G26 | gce | reproduced | none | PciSioSerialDxe: SerialWrite multiplies its transmit timeout by 10 (`Timeout *= 10`); 3 more lines with no code before SerialIo.c line 550 (placeholder comment, ours) | target code + ASSERT lines; not upstream | `04ba18b645` |
| G27 | gce | reconstructed (byte-identical, rev 3 lane4) | none | QemuVideoDxe: two Google PCI display devices, "Google VGA Device" (0x1ae0:0xa001) and "Google Graphics Array" (0x1ae0:0xa002), handled as Bochs variants (enum names ours); Bochs modes are 24-bit (`Width * Height * 3`, ColorDepth 24). Function logic matches; line numbers open Rev 2: the VBE int10h shim is installed only for the 3 VGA-compatible variants; the Google Graphics Array variant gets none (our rev 1 wrongly included it; the image range-checks Variant-3 <= 2). Rev 3: QemuVideoBochsModes is a non-STATIC file-scope global (the image keeps it in .data). | target code, strings, card table; not upstream | `c2267782fc` `cdf52de9e5` `e666471983` |
| G28 | gce | reproduced | review | PciBusDxe: when PcdGoogEarlyPci (host fw_cfg `goog/early-pci`, G11) is 1, PciEnumerator walks every root bridge and sets I/O, memory and bus-master enable on every device below it (`PCI_ENABLE_COMMAND_REGISTER`, "Enabling all PCI devices"); PciScanBus keeps a bridge's already-programmed secondary bus number instead of allocating one; ResetAllPpbBusNumber only clears bridge bus registers with no subordinate bus. Names, comments and 7 code-free placeholder lines ours | target code + strings; not upstream | `a4dee00503`, `4924eb89c8` |
| G29 | gce | reproduced | critical | DxeIpl: HandOffToDxeCore passes PcdPvUefiRequestBase/Size (B7) next to the GHCB to CreateIdentityMappingPageTables; ToSplitPageTable splits pages overlapping the area and Split2MPageTo4K maps its 4K pages shared (no SEV encryption bit, or PcdTdxSharedBitMask on TDX). Split2MPageTo4K is STATIC in the image (emission order), so the IA32 DxeIpl no longer builds. Names and comments ours | target code, PCD tokens 6/7/9, function order; not upstream | `3c44a7d5e0` |
| G30 | gce | reproduced (functions) | critical | BaseMemEncryptTdxLib: the TDX guest drives the private/shared transition itself. SetOrClearSharedBit retries MapGPA on the same region up to 3 times on TDVMCALL_STATUS_RETRY (Google's own retry, not upstream 8a41004643) and re-accepts pages with TdAcceptPages instead of the memory-accept protocol; SetMemorySharedOrPrivate is upstream, shifted +15 lines. Exact in TdxDxe and IoMmuDxe | target code + strings; not upstream; lane3 session | `7b62b8d7b6` (lane3 `860069dd18`) |
| G31 | gce | reproduced (function) | review | TdTcg2Dxe: OnReadyToBoot measures the boot separator with MeasureSeparatorEvent (2) instead of (1), so the separator lands in a different RTMR than upstream; verifiers replaying the CC event log must expect it there | target code; not upstream; lane3 session | `706f6df1ca` |
| G32 | gce | reproduced (own functions) | review | PlatformDxe: PlatformInit calls PvUefiSetMode (2) as its first statement (tells the host a mode change; the meaning of 2 is not known); links PvUefiLib. PlatformDxe's own functions exact; the rest are PvUefiLib (G21) and the library set (lane5). 143/150 -> 192/200 Library order (lane3): PvUefiLib listed first in PlatformDxe.inf [LibraryClasses], which gives the image's library-constructor order (HobLib before DxePciLibI440FxQ35) and link order. | target code, ASSERT lines; not upstream; lane3 session | `38010bf007` (lane3 `668ea51122`), lib order `1835372783` |
| G33 | gce | reconstructed (byte: main body, streaming helpers and TdVmCallStreamGce exact; rev 2) | review | PvUefiLib PvUefiPortIOCall: the runtime transport used after SetVirtualAddressMap on a confidential guest, over channel port 0xAD90 (status/magic handshake, feature-negotiated size, request/response streaming). On TDX the payload is passed in xmm0-15 through TDG.VP.VMCALL (RCX register mask 0xFFFFFFCC exposes those registers to the hypervisor), so it never sits in a shared memory buffer, though the host of course receives it; on SEV it crosses port 0xAD90 dword by dword in the clear. rev 2: PvUefiStreamOut/In load xmm in an inline-asm block, then call an out-of-line BaseLib TDVMCALL helper TdVmCallStreamGce (own X64/TdVmCallStream.nasm, image 0x52e1; args to R11-R15, mask 0xFFFFFFCC, GPR scrub; name ours), with a 32-bit loop and running byte count as in the image; 8 "(placeholder, ours)" lines keep the __LINE__ anchors (PvUefiPortIOCall at 389). Host-visible register values unchanged | target code; lane3 session; rev 2 lane5 (helper decoded by lane2) | `6c2243b8d1` (lane3 `4440fad5be`), rev 2 `489ccf3200`, `ae27dc61e1` |
| G34 | gce | verified (compare) | review | OvmfTpmComponents{Dxe,Pei}.dsc.inc: Tcg2Dxe's router takes Tpm2InstanceLibDTpmSvsm; Tcg2Pei, Tcg2ConfigPei and Tcg2PlatformPei take Tpm2DeviceLibDTpmSvsm (the image's copies carry the SVSM vTPM strings). TdTcg2Dxe is not wired. The shim reaches the SVSM vTPM only when (CcAttr & 0xFFFF) == CCAttrAmdSevSnp; a TD (0x200) always falls back to the MMIO TPM. Closes most of the size gap: Tcg2ConfigPei 1280->128 B, Tcg2PlatformPei 1856->192 B | target strings and sizes; not upstream; lane3 | `d0d4cc055b` |
| G35 | gce | reconstructed (semantic) | none | Tcg2Pei measures a "GCE NonHostInfo" event into PCR0 (EV_NONHOST_INFO, 0x11) between the CRTM version and the main BIOS: a 0x20-byte record naming the confidential-computing type (SEV-SNP 4, SEV-ES 2, SEV 1, Intel TDX 3, none 0). It records what the firmware detected; it does not affect control flow Rev 2 (lane3): BuildNonHostInfo writes the GCE_NONHOST_INFO record with inline stores (16-byte "GCE NonHostInfo" signature, CcType, Reserved zeroed), no CopyMem/ZeroMem calls, as in the image; residue: the image zeroes Reserved byte by byte and returns Info in rax. Rev 3 (lane3): BuildNonHostInfo returns the record pointer (image ends with movq %rdi,%rax); residue: Reserved zeroed by a byte loop in the image. AutoGen (lane5, Tcg2Pei): 12 (placeholder, ours) [Guids] declarations in the module INF reproduce the image's AutoGen.c line count (count image-proven from ProcessLibraryConstructorList's ASSERT lines; names are fillers); ProcessLibraryConstructorList byte-exact. Layout (lane3): MeasureNonHostInfo's forward declaration is one line, so PeimEntryMA and PeimEntryMP land on the image's lines (byte-exact). Library order (lane3): Tcg2Pei.inf no longer lists MemEncryptSevLib itself (it comes through PvUefiLib), which moves PeiMemEncryptSevLib toward the image's link position. Declaration form (lane3): BuildNonHostInfo is declared variadic, `(OUT GCE_NONHOST_INFO *Info, ...)`, and never uses va_start. The image's caller sets %al to 0 before the call (the SysV variadic convention) and the callee has no register-save area; MeasureNonHostInfo is byte-exact. | target disasm (gap audit); not upstream; lane3 | `c4d43b6990`, rev 2 `837bd198a2`, rev 3 `c59841522c`, AutoGen `910c42f8f2`, layout `a5ff36065e`, lib order `6833146e63`, variadic `69c30e2b26` |
| G36 | gce | reconstructed (byte-identical) | review | PciHostBridgeDxe: AllocateResource32InPciWindow reads fw_cfg `etc/pci-crs-whitelist` (up to 11 {UINT32 base, length}) and allocates 32-bit MMIO only inside those windows (its own copy of the reader, not QemuFwCfgAcpiPlatform's); NotifyPhase sends 64-bit BARs up to 2MB below 4GB, sets PcdPciMmio64GoogFlag when a 64-bit allocation succeeds; AllocateResource never gives out I/O port 0; PciHostBridgeUtilityLib's root-bus scan skips buses behind a bridge on a root bus. Open: two DEBUG argument widths, ~60 code-free lines, 6 AutoGen.c lines Rev 3 (lane4): PciHostBridgeDxe.inf lists QemuFwCfgLib first in [LibraryClasses] (our earlier order was a guess; this reproduces the image's library link order) plus 6 unreferenced placeholder GUIDs (ours; image-proven AutoGen count). Byte-identical. | target code + strings; not upstream | `79e1417406` `1208db4932` `30a2a2165f` |
| G38 | gce | reconstructed (semantic) | critical | FallbackEmulationLib (new; name ours) emulating shim's fallback.efi, called from PlatformBootManagerAfterConsole: runs when the host offers PvUefi feature BIT18 (so the untrusted host switches it on); scans the first file system with `\EFI` for `\EFI\<dir>\BOOTX64.CSV` / `BOOT.CSV` (UCS-2 `filename,label,options`), checks only that `\EFI\<dir>\<filename>` has the same size and first 4000 bytes as `\EFI\BOOT\BOOTX64.EFI`, and adds an active Boot#### at the front of BootOrder with the CSV's label and options unchecked (Secure Boot still applies at load). PlatformBootManagerLib: Shell boot option no longer registered, NvVarsFileLib dropped (PlatformBdsRestoreNvVarsFromHardDisk "Is Not Implemented", only connects PCI mass storage) HLIL check (lane3, notes/fallback-emulation-hlil.md): every FallbackEmulationLib function matches the image's behaviour (strings, BootInfo layout, CSV format, directory skip list, 24-entry cap, shim/loader compare); the image has StrCaseCmp. StrCaseCmp's case fold uses the image's unsigned-subtract form. BdsPlatform.c (lane3): upstream's EmuVariablesUpdatedCallback and VisitingFileSystemInstance are kept as uncalled code with the NvVarsFileLib calls removed (they emit nothing); 13 "(placeholder, ours)" lines for the rest of the image-proven layout. Every BdsPlatform.c assert line matches; PlatformBootManagerUnableToBoot and PlatformBootManagerWaitCallback match apart from addresses. Helper arguments (lane3): ReadFileToNewBuffer takes (MaxSize, OUT Size, OUT Buffer, File) as in the image, with its three callers adjusted; same behaviour. Remaining helpers to follow (notes/fallback-helper-argorder.md). Helper arguments, leaves (lane3): GetFileInfo (OUT IsDir, Buffer, BufferSize, File), ReadDirectory (BufferSize, Buffer, OUT ReadSize, Dir) and OpenFile (InfoSize, FileName, Info, OUT IsDir, OUT File, Dir) take the image's argument order; same behaviour. FindBootCsvWithinDirectory and FindBootCsvDirectory take (BufferSize, Buffer, BootInfo, Dir) as in the image. | BdsDxe HLIL; Google function names from DEBUG strings, others ours; not upstream; lane1 subagent | `df134a3c58`, StrCaseCmp `fff1a4a7d8`, BdsPlatform.c `4b4b7fedf6`, ReadFileToNewBuffer `ff06c569a2`, GetFileInfo `896cc89b43`, ReadDirectory `525372235c`, OpenFile `b0837278e9`, FindBootCsv* `b19057575b` |
| G39 | gce | reconstructed (semantic) | review | X86QemuLoadImageLib: if fw_cfg `etc/uefi-ignore-injected-kernel` is 1 byte and non-zero, the legacy bzImage fallback (used when LoadImage of the fw_cfg kernel fails with UNSUPPORTED/ACCESS_DENIED/SECURITY_VIOLATION, i.e. the path that bypasses a Secure Boot rejection) returns EFI_NOT_FOUND Layout (lane3): the etc/uefi-ignore-injected-kernel comment in QemuLoadLegacyImage is 4 lines shorter, as the image's (tail-call) ASSERT lines require; QemuUnloadKernelImage byte-exact. Rev (lane4): no separate IgnoreInjectedKernel flag; the fw_cfg byte IgnoreValue is initialised to 0 and tested directly (`IgnoreValue != 0`) in the no-kernel check, as in the image. Same behaviour. QemuLoadKernelImage byte-exact. | BdsDxe HLIL; not upstream; lane1 subagent | `1ceb6ad613`, layout `99d1b18e2e`, rev `144ea38368` |
| G37 | gce | reconstructed (256/256 functions exact (rev 4), .data identical; .text size matches; rev 3 lane4. Remaining diff: call displacements from library .text order (parked wall); the PcdOpromReservedMemoryBase item was funcmatch noise (lane3)) | review | LegacyBiosDxe: LegacyBiosInstall refuses to start (EFI_INCOMPATIBLE_VERSION) in an SEV or TDX guest; LegacyBiosInt86 reads the interrupt vector table through a global pointer, because with this clang upstream's `((UINT32 *)0)[BiosInt]` is undefined behaviour and the rest of the function is dropped Rev 3: the image does not pre-fill the unused shadow region [0xC0000 + ImageSize, 0x100000) with 0xFF before copying the Legacy16 image, unlike upstream; the SetMem is commented out in place. LegacyBiosInt86 reads the IVT base through a global, the same approach as our NULL-deref fix (no behaviour difference). LegacyBiosInstall refuses to run on SEV or TDX guests, so none of this is reachable on a TD. Rev 4 (lane3): LegacyBiosInt86 reads the IVT base pointer into a local before ACCESS_PAGE0_CODE (declaration and assignment folded onto existing lines, so no __LINE__ moves), which makes it byte-exact. Rev 5 (lane5): before a legacy (CSM) boot, CsmSupportLib PrepareToBoot calls PvUefiSetMode (4) when a BBS device path is present, as in the image (CsmSupportLib links PvUefiLib; include in LegacyPlatform.h). PrepareToBoot byte-exact. | target code; not upstream | `39cb410e1c` `6083b0c70a` `4fa6725c35`, rev 4 `458e2ddf07`, rev 5 `80811537c9` |
| G40 | gce | reconstructed (semantic, partial) | review | PlatformPei links PvUefiLib and calls PvUefiSetMode(1) at the end of InitializePlatform (tells the host PEI platform init is done). SP800-155 events are upstream (U28). Open: APIC IDs from the hypervisor Rev 2 (lane2, gap audit): in PEI, on TDX the 128 KiB PvUefi request buffer at 0x1600000 (PcdOvmfPvUefiSharedMem*) is converted to host-shared (MemEncryptTdxSetPageSharedBit, i.e. MapGPA) and on SEV its C-bit is cleared; it is then reserved from the OS (EfiReservedMemoryType allocation HOB) and recorded in PcdPvUefiRequestBase/Size. In a confidential guest every boot-time PvUefi request and response passes through this host-shared buffer; the runtime path (after SetVirtualAddressMap) uses the G33 XMM transport instead. Rev 3 (lane3): IntelTdx.c and AmdSev.c read PcdOvmfPvUefiSharedMemBase/Size with FixedPcdGet64 (six reads each), so the constant 0x1600000 is inlined as in the image (six immediates; ours had none). Rev 4 (lane3): IntelTdx.c layout fitted to the image (+2 preamble lines, the GCE comment one line shorter, +1 blank line between the PvUefi request base and size stores); all six IntelTdxInitialize ASSERT_RETURN_ERROR __LINE__ values match. Rev 5 (lane4): the MemEncryptTdxSetPageSharedBit result in IntelTdxInitialize is named Status (the image's assert text is "(Status)"), while the PcdSet*S results stay PcdStatus; declared on the existing PcdStatus line. AutoGen (lane5): 8 (placeholder, ours) [Guids] declarations in the module INF reproduce the image's AutoGen.c line count (count image-proven from ProcessLibraryConstructorList's ASSERT lines; names are fillers); ProcessLibraryConstructorList byte-exact. | reconstructed from target; lane2 session | `da27cfecfd` (lane2 `a19523d818`) `7562ef7ff8`, rev 3 `5ff7cb3119`, rev 4 `c0e777ab2c`, rev 5 `8348a8b542`, AutoGen `b00a0c07e8` |
| G41 | gce | reconstructed (semantic) | review | AmdSevDxe links PvUefiLib and calls PvUefiLogBootInfo(3, 0) at the end of its entry point (boot telemetry to the host). The rest of the size gap is the parked SVSM/SNP libraries Rev 2 (lane3): PvUefiLogBootInfo(3, 0) is called from AllowUnacceptedMemory (image t:0x5ec4-0x5eda, before the flag write), not at the end of the entry point; AmdSevDxeOnEndOfDxe byte-exact after the move. | reconstructed from target; lane2 session | `0011dcf7b2` (lane2 `313ee81240`), rev 2 `5dfc61d428` |
| G42 | gce | reconstructed (semantic) | review | PvUefiLib: PvUefiLogModuleLoadEvent (CallCode 5) reports each loaded module's name and base address to the host; GCE's DxeCore calls it from CoreLoadPeImage (wired in G43) | DxeCore HLIL; lane2 session | `b130aef304` (lane2 `325fe5b402`) |
| G43 | gce | reconstructed (semantic) | review | DxeCore links PvUefiLib (default instance) and CoreLoadPeImage calls PvUefiLogModuleLoadEvent (EfiFileName, ImageAddress) for every image with a module name, at the image's call site (inside the PdbPointer block); the name derivation is live in RELEASE too. DxeCore 696/722 -> 708/740 Rev 2 (lane3): in the image, CoreLoadPeImage's load-reporting block, including the PvUefiLogModuleLoadEvent call, is inside DEBUG_CODE_BEGIN/END (DebugCodeEnabled gate at image 0x7326); the earlier revision hoisted it out following upstream 1ec1f5d711. Wrapper restored, line-neutral; the source comment that described the call as available in RELEASE builds is replaced by "(placeholder, ours)" labels of the same line count. CoreLoadPeImage instruction count equals the image's (347); residue is register rotation. Rev 3 (lane3): the load-reporting comment in CoreLoadPeImage is upstream's 3-line text in the image (the earlier revision expanded it to 9 lines, shifting every Image.c ASSERT below by 6); restored, which makes CoreLoadImageCommon, CoreStartImage, CoreExit and CoreExitBootServices byte-exact. Rev 4 (lane3): Image.c's early asserts are +1 in the image: one code-free "(placeholder, ours)" line above the DxeCoreHob.Raw ASSERT in CoreInitializeImageServices, and one line fewer in the load-reporting comment (net zero); placement inferred from the __LINE__ values. CoreInitializeImageServices and CoreReadImageFile byte-exact; no Image.c assert differs from the image. Rev 5 (lane3): one placeholder line moved up into PeCoffEmuProtocolNotify (net zero); PeCoffEmuProtocolNotify byte-exact and every Image.c assert matches the image. | DxeCore HLIL; lane2 session | `278a78f03e` (lane2 `aba0978d7a`), rev 2 `cf4e6def46`, rev 3 `22ac831137`, rev 4 `79bf7c9078`, rev 5 `3f9ec46608` |
| G44 | gce | reconstructed (semantic) | review | Tcg2Pei: MeasureCRTMVersion extends PvUefiGetFirmwareInfo ()'s host-supplied string ("GCE Virtual Firmware v%u" from the host variable FirmwareVersion) into PCR0 as EV_S_CRTM_VERSION instead of PcdFirmwareVersionString, so the CRTM version recorded in PCR0 is whatever the host reports. Tcg2Pei 293/305 -> 304/326 MeasureCRTMVersion is byte-exact since G83 (PvUefiGetFirmwareInfo unprototyped SysV), confirmed on a clean build by lane3. | Tcg2Pei HLIL; lane2 session | `05ba81fe59` (lane2 `1cc437f7b0`) |
| G45 | gce | reconstructed (layout matches) | none | PvUefiLib: firmware info is a struct PVUEFI_FIRMWARE_INFO { CHAR16 Info[0x40]; BOOLEAN VersionPresent (+0x80); BOOLEAN Reserved81; BOOLEAN Initialized (+0x82) }, as in the image's .bss; PvUefiGetFirmwareInfo still returns &Info. Eight consumers' function counts unchanged | image .bss layout; lane2 session | `807a0c4b8d` (lane2 `0c6b01ed93`) |
| G46 | gce | reconstructed (policy exact) | critical | Tcg2Dxe: measured-boot gate before HashAndExtend in TcgDxeHashLogExtendEvent and before MeasurePeImageAndExtend in Tcg2HashLogExtendEvent's PE/COFF branch (ShouldProcessHashExtendEvent, name ours). If the host supplied a firmware version (PvUefi FirmwareVersion present): every event is processed except PCR0 EV_EFI_PLATFORM_FIRMWARE_BLOB and PCR0 EV_POST_CODE. If not: only EV_EFI_GPT_EVENT, any PCR above 6, EV_S_CRTM_VERSION on PCR0 and EV_EFI_BOOT_SERVICES_APPLICATION on PCR4 are processed. A dropped event logs "...is disabled for PcrIndex %x, Event %x" and returns EFI_SUCCESS, so the caller believes it was measured. The host's FirmwareVersion variable therefore decides which TPM measurements happen Rev 2 (lane3): ShouldProcessHashExtendEvent is EFIAPI (ms_abi in the image); both callers, TcgDxeHashLogExtendEvent and Tcg2HashLogExtendEvent, are now byte-exact. The gate body differs only in register allocation and branch-vs-setcc scheduling. Rev 3 (lane3, gap audit): Tcg2Pei has the same gate (its own ShouldProcessHashExtendEvent, EFIAPI) and HashLogExtendEvent skips with "TcgPeiHashLogExtendEvent is disabled for PcrIndex %x, Event %x", so the host steers PEI measurements too; HashLogExtendEvent byte-exact. Rev 4 (lane3): Tcg2Pei __LINE__ layout (gate doc comment condensed, 4 blank/comment lines removed): MeasureFvImage and MeasureMainBios byte-exact, Tcg2Pei 334/358. Open: PeimEntryMA/MP +5, because the image declares MeasureNonHostInfo in a header (no in-file forward declaration) while ours keeps a readable forward declaration. Rev 5 (lane3): explanatory comments removed from the reconstructed Tcg2 source; a load-bearing 8-line comment became an equal-length placeholder (line count proven by the exact functions below it); no binary change. Rev 6 (lane3): Tcg2Dxe ShouldProcessHashExtendEvent in the image's form: CrtmOnPcr0 = (EventType == EV_S_CRTM_VERSION) && (PcrIndex == 0) computed first, then an if-chain (GPT, PcrIndex > 6, CrtmOnPcr0, then the boot-services-application rule), line-neutral. Residue: the image tests GPT before PcrIndex > 6 (4 instructions); Tcg2Pei's copy unchanged (no line slack above byte-exact functions). Tcg2Dxe.c (lane3): our explanatory comment block above ShouldProcessHashExtendEvent removed (charter rule); Tcg2Dxe.c line offset -43 -> -30. Rev 7 (lane3): Tcg2Dxe ShouldProcessHashExtendEvent body in the image's form (test the version flag for zero first; one Result with a single return on the no-host-version branch); same behaviour, 0.748 -> 0.852. Rev 8 (lane3): multi-line DEBUG and call statements above SetupEventLog written on single lines (same code), removing the image-proven 22-line excess; SetupEventLog, MeasureVariable and OnResetNotificationInstall byte-exact. | Tcg2Dxe HLIL (gate @0x10765, callers @0x147a4/@0x14982); not upstream; lane2 session | `902ee7aa2e` (lane2 `c787591eb7`) `31ac0b9198` `d3ca9d3168` `abbebc0954` `5fb984024f`, rev 6 `c55b4e996e`, comment `0b52215dfa`, rev 7 `5f6fa1f5b8`, rev 8 `ae4f7b169c` |
| G47 | gce | verified (compare) | none | OvmfPkgX64.dsc: AmdSvsmLib maps to UefiCpuPkg AmdSvsmLibNull for DXE_DRIVER/UEFI_DRIVER/DXE_RUNTIME_DRIVER, except the MP CpuDxe (its MpInitLib does the SVSM VMSA work), which keeps the real instance. SEC/PEI keep the real instance. Inferred: 7 DXE drivers linking CcExitLib (Ip4Dxe, QemuKernelLoaderFsDxe, QemuRamfbDxe, SmbiosDxe, SmbiosPlatformDxe, UefiPxeBcDxe, VirtioNetDxe) are byte-identical only without the real instance's declarations Rev 2 (lane2, gap audit): IoMmuDxe, AmdSevDxe, SecurityStubDxe and FvbServicesRuntimeDxe also take the real AmdSvsmLib (component overrides), because the image's DXE SNP page-state change goes through AmdSvsmSnpPvalidate (SVSM-aware) even at DXE. An earlier version of this row said DXE uses a raw PVALIDATE path; that was wrong. Rev 3 (lane5): the DXE/RUNTIME/UEFI_DRIVER Null scoping is dropped; every AmdSvsmLib consumer links the real library (the image's Tcg2Dxe, BootScriptExecutorDxe and IoMmuDxe contain its PcdOvmfSnpSecretsBase value 0x80D000), and the 7 non-SEV DXE drivers stay identical because its code is linker-stripped there. Earlier revisions of this row compensated for the G12 misattribution. | compare evidence; not upstream; lane2 | `65eb484128` `9797e80fc1` `18cfcc96e6` |
| G48 | gce | reconstructed (semantic) | review | PlatformInitLib PlatformMemMapInitialization (non-Q35 branch): if fw_cfg `etc/mmcfg_mem_reservation` reads as 1 (8-byte value), PciBase moves up by 256 MiB ("Adjusting PciBase for PCIe MMCFG support!", with the image's two ASSERTs) and the vacated 256 MiB is reserved (reserved-memory HOB plus EfiReservedMemoryType allocation HOB; in the image the reservation happens at the end of the function, here inline, same HOBs). The host thereby influences the guest physical memory layout through an unmeasured fw_cfg item (QemuFwCfgLib has no measurement hook); on TDX the resulting map is not in MRTD Rev 2: the 32-bit PCI MMIO aperture ends at 0xFEBFF000 (just below the IO-APIC at 0xFEC00000) instead of upstream's 0xFC000000 (still 0xFC000000 on upstream master as of 2026-12-23), about 63 MiB more MMIO space; plus a final-PciBase DEBUG. Layout (lane4): PlatformInitLib Platform.c has 8 more code-free lines above PciExBarInitialization in the image; an 8-line "(placeholder, ours)" block makes PciExBarInitialization and PlatformMaxCpuCountInitialization byte-exact. | target disasm (gap audit); GCE/QEMU fw_cfg item, not upstream; lane2 | `68e69e0863` `ae1010f770`, Platform.c layout `cd98869a1f` |
| G49 | gce | reconstructed (layout from the image; purpose inferred) | none | PvUefiLib: the static request buffer mRequest (0x145B0 B) sits inside a block with one unreferenced 4 KiB page before and one after it (struct { GuardBefore[4 KiB]; Request; GuardAfter[4 KiB]; }), as in the image's .data of every PvUefiLib consumer checked (PvUefiPei, PlatformDxe, SecurityStubDxe). Most likely guard padding, so that rounding the buffer out to pages never puts unrelated globals on the same page, but no surviving code page-rounds &mRequest (boot-time requests go through the 0x1600000 shared buffer), so the purpose is inferred, not proven. Closes the uniform +8 KiB .data gap: e.g. PlatformDxe 8576 -> 384 B short, DxeCore 8256 -> 128 B | target .data layout; not upstream; lane2 | `201c32c460` |
| G60 | gce | reconstructed (semantic) | review | DxeTpmMeasurementLib TpmMeasureAndLogData: when the CC measurement protocol is present, GCE measures into the RTMR (CcMeasureAndLogData, PCR->MR mapped; result ignored) and then also into the vTPM (Tpm20MeasureAndLogData), returning the TPM status; without CC it is the upstream TPM2/TPM1.2 path. Upstream (including master as of 2026-12-23) measures to the RTMR only on a CC guest. The vTPM leg goes through Tcg2Dxe's Tcg2HashLogExtendEvent and therefore the host-controlled G46 gate; the RTMR leg does not. Used by QemuFwCfgAcpiPlatform (G19's ACPI blob measurement), SecurityStubDxe and TrEEAcpi Rev 2 (lane4, found with tools/variants.py): the vTPM leg is gated by a build-time BOOLEAN FixedAtBuild PCD read at run time (PcdGetBool; name ours: PcdCcMeasureAlsoToTpm, SecurityPkg.dec, TRUE in GCE's build); with it FALSE only the RTMR is measured and the CC status is returned. TpmMeasureAndLogData byte-exact; the PCD accounts for 9 AutoGen lines in each consumer. | target disasm; not upstream; lane4 | `d6d303de78` `c35e55ce0d` |
| G61 | gce | reconstructed (byte-exact function) | none | CcExitLib CcExitVeHandler.c: 4 code-free placeholder lines (ours) before the #VE-info retrieval so CcExitHandleVe's ASSERT __LINE__ values match the image (699/782); the TDX #VE handler in SecMain is now byte-exact | target __LINE__; lane4 | `9d61fb622a` |
| G62 | gce | withdrawn (misattribution, reverted) | none | WITHDRAWN. G62 linked HashInstanceLibSha512 into TdTcg2Dxe on two pieces of evidence that turned out to belong to SHA-384: BoringSSL implements SHA-384 on the SHA-512 core (so the image's sha512 code is SHA-384's), and the constructor count was taken before G90 added the ACPI timer constructor. With the SHA-512 registration removed (lane3), TdTcg2Dxe's library closure matches the image exactly (all target code present, no over-emission). The image's TdTcg2Dxe registers SHA-384 only, consistent with HashLibTdx accepting only SHA-384 | target disasm, AutoGen constructor count; not upstream; lane4 | `867f4c7325` revert `bc144696c1` |
| G63 | gce | reconstructed (byte-exact function) | user | PlatformInitLib MemDetect.c: two GCE DEBUG_INFO messages as in the image: PlatformGetLowMemoryCB logs "No etc/e820 table exposed by hypervisor." (with __FUNCTION__ passed although the format has no %a), and PlatformGetFirstNonAddress logs "%a: PlatformScanE820 returned error, adjusting FirstNonAddress" when it falls back to the CMOS memory size. The host-provided etc/hardware-info GPA end is already used via upstream 3497fd5c26. PlatformGetLowMemoryCB byte-exact Rev 2 (lane4): two code-free "(placeholder, ours)" blocks in MemDetect.c (22 lines above GetHighestSystemMemoryAddressFromPvhMemmap, 6 above PlatformQemuInitializeRam), counts image-proven, positions inferred (no upstream revision carries the image's text); PlatformGetSystemMemorySizeBelow4gb and PlatformQemuInitializeRam byte-exact. | target code; lane4 session | `72d01d2d76`, rev 2 `75bc4c1b25` |
| G64 | gce | reconstructed (layout) | user | Line layout from the verify-lead sweep (lane4): BaseMemEncryptSevLib PeiDxeVirtualMemory.c (-2/+2, net zero), MpInitLib X64/AmdSev.c (+1), OvmfPkg/Sec AmdSev.c (-3, net zero), with "(placeholder, ours)" lines where needed. SetMemoryEncDec byte-exact in all six consumers, SevSnpCreateAP in both multi-processor CPU copies, SevEsProtocolFailure in PlatformPei Plus (lane4): a 30-line "(placeholder, ours)" block in PlatformDebugLibIoPort makes DebugClearMemory byte-exact in DxeCore. | target code; lane4 session | `c035052223`, DebugClearMemory `9f3018da95` |
| G65 | gce | reconstructed (semantic) | user | PlatformInitLib MemDetect.c: PlatformAddressWidthInitialization has no dynamic 64-bit MMIO window: after PlatformAddressWidthFromCpuid it always derives PhysMemAddressWidth from FirstNonAddress, applies the 36-bit minimum and, on TDX, the 48/52-bit value from the shared-bit position; PcdPciMmio64Base/Size keep the classic aperture. PlatformDynamicMmioWindow and PlatformReservationConflictCB stay in source uncalled, as the image's line numbers show. (Commit message says G98; filed as G65 in lane4's block.) Rev (lane4): PlatformGetFirstNonAddress no longer aligns the 64-bit PCI MMIO base up to the power of two that fits its size (upstream `ALIGN_VALUE (Base, GetPowerOfTwo64 (Size))`); as in the image, the base and size are only 1 GiB-aligned and FirstNonAddress = Base + Size. Behaviour difference: the published 64-bit PCI MMIO aperture can start at a lower, only 1 GiB-aligned address, which also changes FirstNonAddress and so the computed physical address width. Rev 2 (#line realignment, ours; lane4): PlatformAddressWidthInitialization's two asserts are bracketed by `#line` directive pairs on existing blank lines (set to the image's line numbers 582 and 938, then restored), labelled "(placeholder, ours)". The image's lines differ inside this function in a way no line-neutral edit can reproduce without moving exact neighbours; no code change. Byte-exact. | target code; lane4 session | `1001e4a851`, rev `2eee0c76a0`, rev 2 `c80eef4941` |
| G66 | gce | reconstructed (layout) | user | CpuMpPei multi-processor copy (FILE_GUID EDADEB9D): 2 "(placeholder, ours)" [Guids] declarations in PeiMpInitLibMpDepLib.inf (linked only by that copy) reproduce its AutoGen.c line count (image-proven); ProcessLibraryConstructorList asserts match | target code; lane4 session | `ebe5ce4a29` |
| G67 | gce | reconstructed (semantic) | user | PlatformInitLib MemDetect.c PlatformQemuUc32BaseInitialization, i440fx branch: after computing Uc32Size/Uc32Base from low memory, if the fw_cfg file etc/pci-mmio32-hole-base exists its 4-byte value replaces Uc32Base and Uc32Size is recomputed as GetPowerOfTwo32 (SIZE_4GB - Uc32Base), as in the image (the host can set the 32-bit PCI MMIO hole base); Q35 and Cloud Hypervisor paths unchanged. 9 of G63 rev 2's placeholder lines removed so later functions stay aligned | target code; lane4 session | `2be5deff43` |
| G68 | gce | reconstructed (byte-exact functions) | user | PlatformPei/PlatformInitLib: the emulated variable store is not pre-populated: ReserveEmuVariableNvStore calls PlatformInitEmuVariableNvStore unconditionally, and PlatformInitEmuVariableNvStore is a stub returning EFI_SUCCESS, as in the image (the call was hidden behind SECURE_BOOT_FEATURE_ENABLED in ours; the HLIL omits it). Both byte-exact | target code; lane4 session | `16733d4047` |
| G69 | gce | reconstructed (byte-exact function) | user | BaseMemEncryptSevLib PeiDxeVirtualMemory.c InternalMemEncryptSevCreateIdentityMap1G: a missing PML4 entry is allocated (AllocatePageTableMemory (1), ASSERT on failure, zeroed) and mapped present/writable with the encryption mask, instead of failing with RETURN_NO_MAPPING; the idea of upstream c1dd400a13 in the image's simpler form. Byte-exact in AmdSevDxe and PlatformPei | target code; lane4 session | `5622337a7a` |
| G100 | gce | reconstructed (byte-exact function) | user | PlatformInitLib MemDetect.c PlatformQemuUc32BaseInitialization: on i440fx, before the etc/pci-mmio32-hole-base override, Uc32Base is BASE_3GB when low memory exceeds 2 GiB and BASE_2GB otherwise (not 4 GiB minus the power-of-two Uc32Size); Uc32Size is unchanged, so without the fw_cfg file the two need not sum to 4 GiB. The fw_cfg lookup is taken on !RETURN_ERROR. Line layout fitted (image-proven placeholders swapped against G63 rev 2 fillers). Byte-exact | target code; lane4 session | `ab1d300685` |
| G101 | gce | reconstructed | user | PlatformInitLib MemDetect.c PlatformAddressWidthInitialization: the HotPlugMemoryEnd message is logged at DEBUG_INFO, as in the image (DEBUG_VERBOSE upstream) | target code; lane4 session | `3f5375d2b4` |
| G102 | gce | reconstructed (byte-exact functions) | user | BaseMemEncryptSevLib DxeMemEncryptSevLibInternal.c: KvmDetectSevLiveMigrationFeature is an external EFIAPI function, not STATIC, so it stays out-of-line as in the image (the image's copy holds its loop values in rsi/rdi across calls, which are callee-saved only under the MS ABI). Before the second AsmCpuid it sets RegEax = mKvmLeaf + 1 and RegEcx = 0, as the image does. MemEncryptSevLiveMigrationIsEnabled and KvmDetectSevLiveMigrationFeature byte-exact (AmdSevDxe; other consumers drop these functions at link time). Same live-migration detection behaviour | target code; lane4 | `00cd988c25` |
| G103 | gce | reconstructed (structure) | user | BaseCryptLibPvUefi CryptPkcs7VerifyPvUefi.c (SecurityStubDxe): PvUefiWrapPkcs7Data is an external (non-static, SysV) function, so it stays out-of-line and Pkcs7GetSigners calls it, as in the image (image entry 0x115d3). Behaviour unchanged: both already check whether the data is wrapped before wrapping. Neither function is byte-exact yet (open leads in lane4 notes). The non-exact count rises by one because one fused function became the image's two; no exact function lost, SecurityStubDxe differing bytes 92741 -> 92690; merge-lane count warning overridden by the integrator | target code; lane4 | `075271a397` |
| G104 | gce | reconstructed (byte-exact function) | user | BaseCryptLibPvUefi CryptX509PvUefi.c (SecurityStubDxe) X509GetTBSCert: the pointer NULL checks come before the `CertSize > INT_MAX` check, as in the image (that order gives the image's short-circuit branches), and the host call's result is tested with `== EFI_SUCCESS` instead of `!EFI_ERROR`. Behaviour difference: a warning status from the host call is now treated as failure, as the image does. X509GetTBSCert byte-exact | target code; lane4 | `e66ad558f6` |
| G105 | gce | reconstructed (byte-exact function) | user | BaseCryptLibPvUefi CryptAuthenticodePvUefi.c (SecurityStubDxe) AuthenticodeVerify: the host call's result is tested with `== EFI_SUCCESS` instead of `!EFI_ERROR`, as in the image. Behaviour difference: a warning status from the host call is treated as verification failure, as the image does. AuthenticodeVerify byte-exact | target code; lane4 | `34bca0ea54` |
| G106 | gce | reconstructed (behaviour) | user | BaseCryptLibPvUefi CryptPkcs7VerifyPvUefi.c (SecurityStubDxe) Pkcs7GetSigners: the `P7Length > INT_MAX` check comes after the pointer checks, and both host calls are tested with `== EFI_SUCCESS`, as in the image. Behaviour difference: a warning status from either host call is treated as failure, as the image does. Closer to the image (0.489 -> 0.676), not yet byte-exact (register allocation; open lead) | target code; lane4 | `964430c741` |
| G107 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c AllocateAndCopyToSharedPages: EFI_SIZE_TO_PAGES (Size) is computed once into a Pages local, as in the image (it was computed inline twice). Line count within the function unchanged (DEBUG arguments folded onto fewer lines). Same behaviour. Byte-exact in SecurityStubDxe; no other PvUefiLib consumer changes | target code; lane4 | `82cdc173ae` |
| G108 | gce | reconstructed (byte-exact function) | user | QemuFwCfgAcpiPlatform QemuFwCfgAcpi.c PopulatePciCrsFirmwareData: EFIAPI, as in the image (Data arrives in rcx); the whitelist entry-count check is written error-first (too many entries: warn; otherwise populate), same boundary; Mmio64AllocationMade is tested before Mmio64Base != 0; the MMIO32 window's End and Length are computed into locals before Base/End/Length are stored together. Same behaviour; the function's extra lines match the image's later __LINE__ values. Byte-exact | target code; lane4 | `32fb96cc05` |
| G109 | gce | reconstructed (byte-exact function) | user | PvUefiRuntimeDxe: mGoneVirtual has external linkage, as in the image. As a STATIC that is written but never read in this file, the compiler removed the `mGoneVirtual = TRUE` store in the SetVirtualAddressMap handler; the image keeps the store. PvUefiVirtualAddressChangeHandler byte-exact | target code; lane4 | `ccdb9ae0b5` |
| G113 | gce | reconstructed (byte-exact function) | user | PvUefiRuntimeDxe PvUefiRuntimeRegisterEntry: the lock-entry Kind check is written as `(Kind != 1) && (Kind != 2)`, as in the image (was `(UINT8)(Kind - 1) > 1`). Same accepted values {1, 2}. Byte-exact | target code; lane4 | `db19695fbd` |
| G120 | gce | reconstructed (structure) | user | PvUefiRuntimeDxe: PvUefiRuntimeRegister and PvUefiRuntimeCreateVirtualEvent have external linkage, so they stay out-of-line as in the image (Register takes its GetVariable argument, not a folded constant), and mStateC0/mStateC4 are external so the register path's zeroing stores are kept, as in the image. Same behaviour. PvUefiRuntimeCreateVirtualEvent byte-exact; PvUefiRuntimeDxeInitialize closer (0.736 -> 0.946). The non-exact count rises by one because Register is now its own function, as in the image; no exact function lost | target code; lane4 | `bb8edab9d9` |
| G121 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c PvUefiCall: the spin-wait on the host channel (`while ((PvUefiRead (0) & 3) == 2)`) calls CpuPause () on each iteration, as in the image; ours had an empty loop body. Same wait condition; the image issues a PAUSE hint while waiting. The line comes from the blank padding line that followed, so later line numbers are unchanged. PvUefiCall byte-exact in every PvUefiLib consumer | target code; lane4 | `f620694105` |
| G122 | gce | reconstructed (layout) | none | PlatformInitLib Platform.c PlatformMemMapInitialization: our GCE explanatory comments are replaced by the same number of "(placeholder, ours)" lines (charter rule; line numbers unchanged). No code change | ours; lane4 | `3ff6c4a0ab` |
| G123 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c PvUefiStreamOut and PvUefiStreamIn take Count as UINT32, as in the image (both already used only the low 32 bits, via `Total = (UINT32)Count`). In their only caller, PvUefiPortIOCall, this keeps the request size 32-bit and reproduces the image's code. Same behaviour; line count unchanged. PvUefiPortIOCall byte-exact in all 11 consumers; the two stream functions stay byte-exact | target code; lane4 | `11ec3cd84f` |
| G124 | gce | reconstructed (byte-exact function) | user | CsmSupportLib EfiGetPlatformIdeHandle (GetPlatformHandle, BdsDxe): the onboard IDE match also accepts Intel device ID 0x7111 (82371AB/PIIX4 IDE), tested before 0x7010 (V_PIIX4_IDE_DEVICE_ID, which is actually the PIIX3 ID), as in the image. Behaviour difference: an IDE controller with device ID 0x7111 is now chosen as the platform IDE handle (CSM legacy-boot path). Byte-exact | target code; lane4 | `b8b0b6173d` |
| G125 | gce | reconstructed (byte-exact function) | user | Tcg2Dxe DriverEntry: the EFI_TCG2_BOOT_SERVICE_CAPABILITY filled at start-up has StructureVersion and ProtocolVersion 1.0 (both minor versions 0), as in the image; ours had 1.1. Behaviour difference: the TCG2 protocol reports versions 1.0, so Tcg2GetCapability takes its 1.0 path (the `ProtocolVersion.Minor > 0` branch is not entered). Byte-exact | target code; lane4 | `addc2963a9` |
| G126 | gce | reconstructed (byte-exact function) | user | FallbackEmulationLib (BdsDxe) StrCaseCmp: the return value upper-cases and masks each character inline in the return expression, `(INTN)(CHAR16)(upper First) - (INTN)(CHAR16)(upper Second)`, as in the image, instead of reusing the loop's upper-cased locals. Same value. Byte-exact | target code; lane4 | `b66e2a9666` |
| G127 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c PvUefiInitFirmwareInfo (inlined into PvUefiGetFirmwareInfo): the not-found check is `ASSERT (Status == EFI_NOT_FOUND)`, as in the image (was `if (Status != EFI_NOT_FOUND) ASSERT (FALSE)`), and the empty-version UnicodeSPrint no longer passes the unused Version argument, which keeps the two UnicodeSPrint calls separate as in the image. Same behaviour; line count unchanged. PvUefiGetFirmwareInfo byte-exact in Tcg2Dxe and Tcg2Pei | target code; lane4 | `109091a06f` |
| G128 | gce | reconstructed (structure) | user | Tcg2Dxe ShouldProcessHashExtendEvent: the else-arm condition is written `(PcrIndex != 0) || ((EventType != EV_EFI_HANDOFF_TABLES/BLOB) && (EventType != EV_POST_CODE))` in the image's operand order. Same set of events extended (truth table unchanged). Closer to the image (22 -> 4 differing instructions), not yet byte-exact Rev (lane4): Tcg2Pei's ShouldProcessHashExtendEvent rewritten from one flat OR to the image's default-TRUE if-structure (the image uses this form in both modules). Same accepted events; truth table enumerated (GPT event; PcrIndex > 6; S-CRTM version on PCR0; boot-services application on PCR4; and, when firmware info is present, PcrIndex != 0 or an event other than POST_CODE/firmware blob). 13 -> 4 differing instructions. | target code; lane4 | `ac2562f1c3`, Tcg2Pei rev `83eb6e7d31` |
| G129 | gce | reconstructed (byte-exact function) | user | PlatformPei AmdSev.c AmdSevInitialize: two `ASSERT (TRUE)` lines, labelled "(placeholder, ours)", stand where the image has two asserts whose conditions are compile-time true (the image shows the asserts but not their conditions, so none is invented); the inlined AmdSevEsInitialize asserts get the image's line numbers through a labelled net-zero `#line` pair; one blank line aligns the PcdSet64S assert. Our GCE comment was shortened to make room. No behaviour change. Byte-exact | target code; lane4 | `47eb91cd1c` |
| G150 | gce | reconstructed (byte-exact function) | user | PlatformPei IntelTdx.c IntelTdxInitialize: two `ASSERT (TRUE)` lines, labelled "(placeholder, ours)", stand where the image has two asserts with compile-time-true conditions just before the PvUefi request-base PcdSet64S (the same pattern as G129 in AmdSevInitialize; conditions not invented). Our GCE comment was shortened to keep the line count. No behaviour change. Byte-exact | target code; lane4 | `d19dcf4310` |
| G151 | gce | reconstructed (byte-exact function) | user | PlatformInitLib Platform.c PlatformMemMapInitialization: when the host requests the MMCONFIG memory reservation (non-Q35, fw_cfg etc/mmcfg_mem_reservation), the function sets a flag and advances PciBase by 256 MiB, and builds the reservation HOBs (PlatformAddReservedMemoryBaseSizeHob plus BuildMemoryAllocationHob at PlatformInfoHob->Uc32Base) later, in the final memory-map section, as in the image; ours built them inline. Same 256 MiB range, base, size and type reserved; only the order of HOBs in the HOB list changes, matching the image. Five assert line numbers set with labelled net-zero `#line` directives. Byte-exact | target code (with HLIL); lane4 | `42f7ee33f7` |
| G152 | gce | reconstructed (structure) | user | QemuFwCfgAcpiPlatform ApplyPcdWindowOverrides: the 64-bit MMIO override check is written `if (Below4G || (Size == 0)) {} else { <apply> }`, as in the image (was the negated AND form). Same behaviour; line count unchanged. Closer to the image (23 -> 18 differing instructions), not yet byte-exact | target code; lane4 | `022bd9bf32` |
| G153 | gce | reconstructed (byte-exact function) | user | PvUefiRuntimeDxe PvUefiRuntimeDxeInitialize: the SharedBase local is UINT32, read as `(UINT32)PcdGet64 (PcdOvmfPvUefiSharedMemBase)`, as in the image (the PCD itself stays UINT64, since PvUefiLib reads it at 64 bits). Same value (the fixed base is 0x1600000, below 4 GiB). Ten assert line numbers set with labelled `#line` directives. Byte-exact | target code; lane4 | `bcd1dece0d` |
| G154 | gce | reconstructed (structure) | user | TdxDxe: TdxDxeEnableTdFeatures takes the caller's TD_RETURN_DATA by pointer and uses it for the VM_RD/VM_WR calls, with a separate local only for the SYS_RD read, as in the image; the caller passes &TdReturnData (the VM-call results are consumed before TDINFO overwrites the buffer). Same behaviour. The stack frame and buffer slots now match the image; TdxDxeEntryPoint not yet byte-exact | target code; lane4 | `492245ff7d` |
| G155 | gce | reconstructed (behaviour) | user | TdxDxe TdxDxeEnableTdFeatures: the two TDG.VM.WR calls pass the TDCALL inputs the image passes: `TdCallGce (VM_WR, 0, TD_FIELD_TDCS_CTL, Bit, Bit, NULL)`, i.e. RAX = 8, RCX = 0, RDX = 0x1110000300000017 (TDCS_CTL), R8 = Bit (data), R9 = Bit (mask), with Bit = 0x8 (REDUCED_VE) and then 0x2 (TOPOLOGY_ENUM). Corrects G81, which passed the field in RCX, the bit in RDX and R8, and 0 in R9 (a zero write mask, so the writes did not set the bits the image sets). Closer to the image (43 -> 35 differing instructions); remaining difference is register allocation | target code; lane4 | `22971510ad` |
| G156 | gce | reconstructed (layout) | user | AmdSevDxe DxeMemEncryptSevLibInternal.c: MemEncryptSevLiveMigrationIsEnabled sits after MemEncryptSevSnpIsEnabled, as in the image's function order; step 1 of 2 (KvmDetectSevLiveMigrationFeature's object placement follows as G157). Size unchanged (123392 = target), 162/162 exact | target code; lane4 | `86af821544` |
| G157 | gce | reconstructed (layout) | user | AmdSevDxe DxeMemEncryptSevLib: KvmDetectSevLiveMigrationFeature in its own object, DxeMemEncryptSevLibKvmDetect.c, listed first in [Sources.X64] (before X64/DxeSnpSystemRamValidate.c), so it links just before MemEncryptSevSnpPreValidateSystemRam as in the image. AmdSevDxe .text order LCS 97.4% -> 98.3%, ndiff 12647 -> 12234, size = target; the remaining movers are PvUefiLib's | target code; lane4 | `2bd18319b1` |
| G160 | gce | reconstructed (structure) | user | BdsDxe FallbackEmulationLib: each handle Close() status is folded the compact way, `if (!EFI_ERROR (Status)) { Status = CloseStatus; }`, as in the image (4 sites; same behaviour, first error wins). GetBootInfo 0.634 -> 0.654, FindBootCsvDirectory 0.874 -> 0.885; non-exact count unchanged (26) | target code; lane3 | `0b4a86929e` |
| G110 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe) BuildCsvTargetPath: the body sits inside one positive guard, `if (FileName != NULL && CsvDir != NULL) { ... } return result;`, with a single return, as in the image (it previously returned early on NULL). Same result for every input; function closer to the image (0.380 -> 0.630), not yet byte-exact Superseded by G131 (the image returns early). | target code; lane3 | `7bfb1137c6` |
| G111 | gce | reconstructed (layout) | user | BaseMemEncryptSevLib (DXE instance): mCurrentAttrRead/mCurrentAttr are defined in their own source file, DxeMemEncryptSevLibCurrentAttr.c (our name; Google's file name is unknown), listed after DxeMemEncryptSevLibInternal.c, and declared extern there. In the image these two globals sit after the static SEV encryption-mask cache in .bss, which needs them in an object that links later. Behaviour unchanged. FvbServicesRuntimeDxe byte-identical; BootScriptExecutorDxe and CpuDxe copies that drop these globals stay identical; IoMmuDxe and AmdSevDxe slightly closer | target data layout; lane3 | `9857648355` |
| G112 | gce | reconstructed (semantic) | user | BaseMemEncryptSevLib PEI instance (PeiMemEncryptSevLibInternal.c): SEV status and the C-bit mask come from the CPU, as in the image. On first use it reads CPUID 0x80000000 and, if leaf 0x8000001F exists, CPUID 0x8000001F; when SEV is reported it sets the mask from EBX[5:0] and reads the SEV_STATUS MSR, caching mask, status and a checked flag in statics (declared in that order, matching the image's .bss). The getters extract bits from the cached status. Previously our PEI instance read these values from the SEC work area in guest memory (the GuestType-checked work-area form). Trust-source change: PEI now takes SEV state from the MSR and CPUID, not from memory written by SEC. Nearest upstream: before f1d1c337e7, but the image computes mask and status together. TpmMmioSevDecryptPei and the smaller CpuMpPei copy reproduce; no function lost anywhere | target code; lane3 | `3a9ed8e83f` |
| G114 | gce | reconstructed (value) | user | PvUefiLib.c: the vendor GUID of the host-provided FirmwareVersion variable is A2858E46-A37F-456A-8C79-0C1FE48B65FF, as in the image. Our previous value had the last two bytes wrong (EAAE), so the GetVariable lookup used a different vendor namespace and would not find the host's firmware version | target data; lane3 | `bcb1301959` |
| G115 | gce | reconstructed (layout) | user | PvUefiLib.c PvUefiStreamOut/PvUefiStreamIn call BaseLib's TdVmCallGce for each chunk, as in the image, instead of our TdVmCallStreamGce, which had an identical body; BaseLib X64/TdVmCallStream.nasm and its [Sources] entry are removed and the BaseLib.h prototype renamed. Same behaviour; line count unchanged. Removes a duplicate 144-byte function, the +128 size difference in AmdSevDxe, BdsDxe, DxeCore, PlatformDxe, PvUefiPei and Tcg2Dxe; PlatformPei improves too, and every REBASED PEIM now sits at the image's firmware-volume address | target code; lane3 | `cbf9d4293e` |
| G116 | gce | reconstructed (layout) | user | PvUefiLib.c: the small accessor functions near the top (PvUefiReadFeatures, PvUefiWriteFeatures, PvUefiReadMagic, PvUefiIsPresent, PvUefiWriteMagic) are defined in the image's order; placeholders keep every embedded line number unchanged. Same code. Function order closer in PvUefiPei (93.5% -> 96.1%) and DxeCore (99.1% -> 99.5%); no module changes status | target code; lane3 | `f10c8beb52` |
| G117 | gce | reconstructed (layout) | none | DxeCore: the per-module library-order override places DxeCcProbeLib right after PlatformDebugLibIoPort and before BasePciCf8Lib, as in the image (our sort placed it after BaseAcpiTimerLib). DxeCcProbeLib has a constructor, so its constructor call moves too; DxeCcProbeLibConstructor and ProcessLibraryConstructorList stay byte-exact, confirming the image's constructor order. DxeCore function order 99.5% -> 99.6% | target link order; lane3 | `63799593af` |
| G118 | gce | reconstructed (layout) | user | PvUefiLib feature-negotiation functions: a new instance, PvUefiCpuLib.inf (-DPVUEFI_FEATURE_EARLY), used by the multiprocessor CpuMpPei and CpuDxe copies, defines PvUefiNegotiateFeatures and PvUefiSnpKnownApicIdsSupported early in PvUefiLib.c, as the image does for the CPU modules; the default instance defines that pair late (after PvUefiCall), and PvUefiMaxDataSize is moved late in both, matching the image's order for the other consumers. Both positions use #ifdef/#ifndef with labelled `#line` directives so every embedded line number is unchanged in both builds. B16/B18 override entries renamed to PvUefiCpuLib. Same code. PvUefiPei function order 96.1% -> 98.7%, DxeCore 99.6% -> 99.8%; no module changes status | target code; lane3 | `e6eca7ab32` |
| G119 | gce | reconstructed (value) | user | PcdTcgLogAreaMinLen is 0x40000 (256 KiB) for the two measurement drivers that allocate the event log, Tcg2Dxe and TdTcg2Dxe (per-module <PcdsFixedAtBuild>), as in the image, instead of the 64 KiB SecurityPkg default; every other consumer keeps 0x10000 (a global change broke 7 identical modules). Behaviour difference: the TPM 2.0 and TDX measurement event log area is 256 KiB | target data; lane3 | `3bdd8aa5ee` |
| G70 | gce (third-party, carried) | reconstructed (semantic) | review | AmdSevDxe / DxeMemEncryptSevLib: SEV live migration. KvmDetectSevLiveMigrationFeature finds the KVM CPUID signature ("KVMKVMKVM") and KVM_FEATURE_MIGRATION_CONTROL (leaf 0x40000001 EAX bit 17); MemEncryptSevLiveMigrationIsEnabled caches it (placed in DxeMemEncryptSevLib as in the series; the image's function boundaries agree). At EndOfDxe AmdSevDxe sets the non-volatile, runtime-visible variable SevLiveMigrationEnabled=1 (gAmdSevMemEncryptGuid, OvmfPkg.dec) to tell the OS the hypervisor can live-migrate this encrypted guest. Only on SEV guests (the entry point returns early otherwise), so inert on a TD Rev 2 (lane3): the EndOfDxe CreateEventEx(AmdSevDxeOnEndOfDxe) is on the non-SNP path only, after the SNP branch (which returns via InstallConfigurationTable), as in the image; event groups verified by GUID bytes. Rev 3 (lane4): in the image AmdSevDxeOnEndOfDxe is defined before ResolveUnacceptedMemory (body moved verbatim); with a 4-line "(placeholder, ours)" block above AmdSevMemoryAccept and a shorter live-migration comment, every AmdSevDxe.c assert line matches the image. AmdSevMemoryAccept, ResolveUnacceptedMemory and AmdSevDxeEntryPoint byte-exact; module size equals the image's. | Ashish Kalra's 2021 OVMF SEV live-migration series (not merged upstream), as carried by GCE; target disasm; lane5 | `1ef189f6f1`, rev 2 `f50d09deab`, rev 3 `bfca6867eb` |
| G71 | gce | reconstructed (byte-exact function) | none | DxeMemEncryptSevLibInternal.c MemEncryptSevGetEncryptionMask (DXE instance): the SEV C-bit mask is computed from CPUID Fn8000001F EBX[5:0] (1 << (EBX & 0x3F)), where upstream (since 2021) reads PcdPteMemoryEncryptionAddressOrMask. Same value on SEV hardware; SEV only, inert on TDX. Byte-exact in every DXE SEV consumer (IoMmuDxe +44 -> +6, FvbServicesRuntimeDxe instruction-complete) | target disasm; not upstream; lane5 | `f628f19aec` |
| G72 | gce (placeholder) | placeholder (count only) | review | CcExitVcHandler.c: GCE's file has 35 more lines before VmgExitIssueAssert than upstream plus our backports (image ASSERT __LINE__ 2044 vs 2009). No reproduced module contains code from those lines (checked in all 33 CcExitLib consumers), so their content is unknown: comments, a longer header, a disabled block, or code every module strips. A 35-line code-free placeholder (ours) reproduces the count only, making BootScriptExecutorDxe byte-identical. Security note: this is part of the SEV #VC handler, and those 35 lines of Google's source are not visible to us | target __LINE__; lane5 | `30326e09f4` |
| G73 | gce | reconstructed (layout) | user | HashLibTdx (TdTcg2Dxe only): 105 "(placeholder, ours)" [Guids] declarations in HashLibTdx.inf reproduce the image's AutoGen.c line count for TdTcg2Dxe (count image-proven from ProcessLibraryConstructorList's ASSERT lines, attributed to HashLibTdx by autogensolve; names are fillers, Google's declarations are stripped from the binary). ProcessLibraryConstructorList byte-exact | target code; lane5 session | `e0e83b51b4` |
| G74 | gce | reconstructed (layout) | user | PvUefiRuntimeLib (PvUefiRuntimeDxe only): one fewer "(placeholder, ours)" [Guids] filler (gEfiHobMemoryAllocModuleGuid, unique to this single-consumer INF) so AutoGen.c is one line shorter, matching the image's uniform -1 on ProcessLibraryConstructorList's ASSERT lines (475..505). Constructor order already matched; the earlier order anomaly was a verify-lead aligner artifact. ProcessLibraryConstructorList byte-exact | target code; lane5 | `b7bb6082ad` |
| G75 | gce | reconstructed (semantic) | user | FallbackEmulationLib (BdsDxe): whether BdsDxe emulates the shim fallback is decided by the presence of a GUID HOB (D3B46F3B-D441-1244-9A12-0012273FC14D), as in the image, not by a host feature bit. PvUefiQueryFallbackEmulation (moved out of the shared PvUefiLib into FallbackEmulationLib, EFIAPI) returns the data of the first HOB with that GUID, or NULL, cached on first use; FallbackEmulationEnabled returns whether that is non-NULL. No SEC or PEI module in the firmware produces this HOB (the GUID appears only in BdsDxe in both the TDX and SNP images, and no PEIM builds GUID HOBs from host-supplied data), so emulation is off. Behaviour change: our previous version asked the host (PvUefiNegotiateFeatures, feature bit 18), which let the hypervisor turn emulation on. The GUID is a file-scope constant (not an AutoGen [Guids] entry) and the vacated PvUefiLib.c lines are a line-neutral placeholder, so no other PvUefiLib consumer changes. Both functions byte-exact | target code and PEIM scan; lane5 | `21f77cf35e` |
| G76 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe): the file helpers take the file or directory protocol first, as in the image: ReadFileToNewBuffer (File, Buffer, BufferSize, MaxSize), GetFileInfo (File, BufferSize, Buffer, IsDir), OpenFile (Dir, File, FileName, InfoSize, Info, IsDir), ReadDirectory (Dir, ReadSize, Buffer, BufferSize). Same behaviour. OpenFile byte-exact; the other helpers closer | target code; lane5 | `d4b7f646eb` |
| G77 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe): FindBootCsvWithinDirectory and FindBootCsvDirectory take (Dir or EfiDir, BootInfo, Buffer, BufferSize), as in the image (confirmed from entry registers). Same behaviour; both closer to the image. With G76 this completes the helper signature fixes in this file | target code; lane5 | `7c70d7b2e2` |
| G78 | gce | reconstructed (byte-exact function) | user | FallbackEmulationLib (BdsDxe): size arguments printed with %d in DEBUG messages are cast to 32 bits, as in the image (the variables stay UINTN; sizes are capped far below 2^32, so output is unchanged). ReadDirectory byte-exact; GetFileInfo and ReadFileToNewBuffer closer | target code; lane5 | `35576f4505` |
| G79 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe) EmulateFallbackShim: the FALLBACK_BOOT_INFO local is cleared by assigning each field (five inline stores, as in the image) instead of a ZeroMem call, and HandleCount is printed with %d as a 32-bit value. Same behaviour. Closer to the image (0.731 -> 0.783), not yet byte-exact | target code; lane5 | `826d639671` |
| G80 | gce | reconstructed (byte-exact function) | user | AmdSevDxe AllowUnacceptedMemory logs boot event 3 through a no-argument EFIAPI wrapper in PvUefiLib (PvUefiLogBootInfoEvent3, our name; Google's is unknown) that tail-calls PvUefiLogBootInfo (3, 0), as in the image, where the wrapper is defined immediately before PvUefiLogBootInfo. A forward declaration plus a `#line` directive keep every later __LINE__ in PvUefiLib.c unchanged. Same behaviour. AllowUnacceptedMemory byte-exact; no other PvUefiLib consumer changes | target code; lane2 | `873f908907` |
| G81 | gce | reconstructed (structure) | user | TdxDxe TdxDxeEnableTdFeatures: the TD VM_RD and VM_WR TDCALLs go through the six-input TdCallGce wrapper (G4's assembly, now declared in BaseLib.h), as in the image, passing 0 as the fifth input (R9) and the results pointer in the next stack slot; the SYS_RD read stays on TdCall. Previously the VM_WR calls left the write mask in R9. Closer to the image (TdxDxeEntryPoint 793 -> 798 of the image's 800 instructions); remaining difference is stack-slot assignment The VM_WR argument order is corrected by G155. | target code; lane2 | `2c7d553d89` |
| G130 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe) ParseCsvAndAddBootOption: the character counter in the error-path CSV dump (newline every 10 characters) is UINT32, as in the image (32-bit div/imul); it was UINTN. Same behaviour (CSV lines are far shorter than 2^32). Closer to the image, not yet byte-exact | target code; lane5 | `fc10d0c861` |
| G131 | gce | reconstructed (byte-exact function) | user | FallbackEmulationLib (BdsDxe) BuildCsvTargetPath: NULL FileName or CsvDir returns early (`if ((FileName == NULL) || (CsvDir == NULL)) return Path;`) with the body unindented, as in the image (two sequential tests). Supersedes G110's single positive guard. Same behaviour. Byte-exact | target code; lane5 | `358212fb93` |
| G132 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe) ParseCsvAndAddBootOption: the error-path dump walks the line with a pointer alongside the counter, and the options length is UINT32, as in the image. Same behaviour. Closer to the image, not yet byte-exact | target code; lane5 | `0ced493b1e` |
| G133 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c PvUefiGetVariable: the NULL checks are written in the order VariableName, DataSize, VendorGuid, and MaxSize is INT32, as in the image (MaxSize holds PvUefiMaxDataSize (), a small fixed bound chosen by feature bits, so its value is unchanged). Same behaviour. Byte-exact in PvUefiPei, PvUefiRuntimeDxe, Tcg2Dxe and Tcg2Pei. Found by tools/varsearch.py | target code; lane5 | `de6e7af57e` |
| G134 | gce | reconstructed (byte-exact function) | user | PvUefiLib runtime instance (PvUefiRuntimeLib.inf): PvUefiGoneVirtual reads PvUefiRuntimeDxe's mGoneVirtual flag directly, as in the image, instead of calling EfiGoneVirtual () (-DPVUEFI_GONE_VIRTUAL=mGoneVirtual; the extern declaration replaces a blank line in PvUefiLib.c, so no line numbers move). Both flags become TRUE at SetVirtualAddressMap, so behaviour is the same. Byte-exact in all consumers | target code; lane5 | `fee8b406a1` |
| G135 | gce | reconstructed (structure) | user | PvUefiLib.c crypt helpers (SecurityStubDxe): FreeSharedPages takes (Buffer, Size), as in the image (the order was reversed; all seven callers updated), and PvUefiX509GetTbsCert computes the TBS offset from the request field mRequest.u.X509GetTbsCert.Cert, as in the image, rather than the local copy (same value, since the host returns it unchanged). Same behaviour. Crypt wrappers closer, not yet byte-exact | target code; lane5 | `f597160e82` |
| G136 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c crypt instance (SecurityStubDxe) PvUefiX509GetTbsCert: PERF_FUNCTION_BEGIN/END are wrapped in `if (!PvUefiGoneVirtual ())`, as in the image (in this instance PvUefiGoneVirtual is an out-of-line stub returning FALSE, so the PERF calls still run). Same behaviour; the existing `#line` directive keeps later line numbers unchanged. Byte-exact | target code; lane5 | `d7b6ba407c` |
| G137 | gce | reconstructed (structure) | user | PvUefiLib.c crypt instance (SecurityStubDxe): PvUefiAuthenticodeVerify and PvUefiPkcs7GetSigners wrap PERF_FUNCTION_BEGIN/END in `if (!PvUefiGoneVirtual ())`, as in the image (same behaviour: the check is FALSE in this instance). A labelled `#line 1201` keeps PvUefiPkcs7GetSigners' assert line numbers at the image's values. Closer to the image, not yet byte-exact | target code; lane5 | `92099ee1dd` || G90 | gce | reconstructed (semantic) | none | TdTcg2Dxe links TimerLib, so the DxeAcpiTimerLib constructor runs (probes the PCI host bridge for the ACPI PM timer base) as in the image; all of the image's timer-library code is now present. Which library pulls TimerLib in Google's tree is unknown, so the edge is on the module INF | target disasm (gap audit); lane3 | `d3ad8ecd0f` |
| G138 | gce | reconstructed (byte-exact functions) | user | PvUefiLib crypt instance (PvUefiCryptLib.inf, SecurityStubDxe): PvUefiIsConfidential uses the SysV calling convention and PvUefiGoneVirtual uses EFIAPI, as in the image, while the base and runtime instances keep the opposite conventions (EFIAPI and SysV), selected per instance by two CC_FLAGS macros (PVUEFI_CONF_ABI, PVUEFI_GV_ABI). Same behaviour; base and runtime bytes unchanged. Byte-exact: PvUefiIsConfidential, PvUefiRequestInPlace, AllocateSharedPages, AllocateAndCopyToSharedPages, PvUefiAuthenticodeVerify | target code; lane5 | `741b5eb636` |
| G139 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c crypt instance CopyFromSharedPages: takes (Dst, Size, Shared), as in the image (both callers updated), and tests `Size != 0` with a non-short-circuit `&`, so PvUefiIsConfidential is always called, as in the image. Same behaviour. Byte-exact | target code; lane5 | `c84ede23ec` |
| G140 | gce | reconstructed (byte-exact function) | user | PvUefiLib.c crypt instance FreeSharedPages: the body is guarded by `if ((Size != 0) & PvUefiIsConfidential ())`, a non-short-circuit test as in the image (PvUefiIsConfidential is always called). Same behaviour; two blank lines below keep the file's line count unchanged. Byte-exact | target code; lane5 | `e652d20d4c` |
| G141 | gce | reconstructed (byte-exact functions) | user | BaseCryptLibPvUefi (SecurityStubDxe): the PKCS#7 wrappers allocate and free with BaseCryptLib's malloc ()/free () (SysCall/BaseMemAllocation.c, now compiled into BaseCryptLibPvUefi) instead of AllocatePool/FreePool, as in the image. Behaviour difference: these buffers now carry malloc's 16-byte size header (signature 'cmhd'), and free asserts on it. Byte-exact: PvUefiWrapPkcs7Data, Pkcs7GetSigners, Pkcs7FreeSigners, malloc, free | target code; lane5 | `a8e1cc724a` |
| G142 | gce | reconstructed (behaviour) | user | PvUefiLib.c crypt instance PvUefiPkcs7GetSigners: when CertStack and TrustedCert are both NULL (the size query OpenSSL's first pass makes), the function now sends the request to the host and returns the required buffer sizes in *StackLength and *CertLength, as in the image. Behaviour difference: our previous version skipped the host call in that case and returned stale sizes. The branches are laid out as in the image (size-query first); a labelled `#line 1259` keeps the fetch-path assert line numbers. Closer to the image (0.699 -> 0.775), not yet byte-exact | target code; lane5 | `4fee1baaa6` |
| G143 | gce | reconstructed (structure) | user | FallbackEmulationLib (BdsDxe) ProcessCsv: the four NULL checks are written as one negated all-non-NULL test in the image's operand order, and the function has the image's single exit (status chosen in one place, one shared free, one return). Same behaviour. Closer to the image (0.554 -> 0.701; instruction count now equal), not yet byte-exact | target code; lane5 | `a4711cd0a7` |
| G144 | gce | reconstructed (structure) | user | PvUefiRuntimeDxe: PvUefiRuntimeCreateVirtualEvent uses the SysV convention (no EFIAPI), as in the image, so its caller PvUefiRuntimeRegister saves rsi/rdi/rbx and keeps GetVariable in rbx as the image does (CreateVirtualEvent stays byte-exact); the mState zeroing stores are in the image's order. Same behaviour; line count unchanged. PvUefiRuntimeRegister closer (0.681 -> 0.863), not yet byte-exact | target code; lane5 | `4c7ce415b3` |
| G145 | gce | reconstructed (structure) | user | PvUefiLib crypt instance (SecurityStubDxe): PvUefiGoneVirtual is a constant-FALSE function in its own source file, compiled only into PvUefiCryptLib (EFIAPI, per G138), as in the image, where the crypt code calls an out-of-line `xor eax,eax; ret` stub. Being in a separate file it is not folded into callers, so their confidential-path branches stay. Base and runtime instances keep reading the global. Same behaviour for the crypt code (it was already always FALSE there) | target code; lane5 | `e6d39c7ec5` |
| G91 | gce | reconstructed (byte-identical function) | user | TdTcg2Dxe: TcgCommLogEvent has no DEBUG ((DEBUG_INFO, "It is 800155Event.\n")) in the Record800155Event branch, which our source (upstream form) logs; the image has no code there (gapaudit 12 built-only, 0 target-only). The source line is kept as a code-free "(placeholder, ours)" line so the __LINE__ of the byte-exact functions below (MapPcrToMrIndex ASSERT at 961) is unchanged. TcgCommLogEvent byte-exact; module size matches (53504); 212/216 functions exact, residue InstallAcpiTable/DriverEntry register allocation, AutoGen constructor order, library order | target code; lane3 session | `11defe3eca` |
| G92 | gce | reconstructed (byte-exact function) | user | SVSM vTPM shim (Tpm2PtpSvsmShim.c, shared by Tcg2Pei, Tcg2Dxe, Tcg2ConfigPei, Tcg2PlatformPei): TryUseSvsmVTpm reads PcdSvsmVTpmPresence first and then gates on MemEncryptSevSnpIsEnabled() (SEV status), with no ConfidentialComputingGuestHas/AmdMemEncryptionAttrCheck (absent from all four image modules). This is the series before its final U58 form (U57 e868ece3c7 had presence-first; U58 c2d8e92367 added the CC-attribute gate); no posted revision matched byte for byte, so recorded as the GCE form. MemEncryptSevLib (and OvmfPkg.dec) added to both shim INFs, resolving to each consumer's existing instance. TryUseSvsmVTpm byte-exact in all four modules; removing the 74 lines aligns the file's __LINE__ with the image | target code; U57/U58 lineage; lane3 session | `ae3a5f8648` |
| G93 | gce | reconstructed (layout) | user | TdTcg2Dxe: the image's TdTcg2Dxe.c has six more code-free lines in InstallAcpiTable above the install call (every ASSERT from there through DriverEntry to end of file is +6 in the image); a six-line "(placeholder, ours)" block reproduces it. InstallAcpiTable and DriverEntry byte-exact; TdTcg2Dxe 214/216 functions exact | target code; lane3 session | `41b4fd4abb` |
| G94 | gce | reconstructed (byte-exact functions) | user | BdsDxe UefiBootManagerLib: BmConnectAllDriversToAllControllers is instrumented with PERF_FUNCTION_BEGIN/END (upstream has neither); with BasePerformanceLibNull they expand to a PERF_GENERAL_TYPE-gated call to the empty LogPerformanceMeasurement stub. One code-free "(placeholder, ours)" line completes BmConnect.c's line layout. BmConnectAllDriversToAllControllers and EfiBootManagerConnectDevicePath byte-exact | target code; lane3 session | `5dcb6dd7fc` |
| G95 | gce | reconstructed (semantic) | user | DxeImageVerificationLib (SecurityStubDxe): in the image, IsForbiddenByDbx forbids on any dbx certificate or hash match; it does not read dbt (EFI_IMAGE_SECURITY_DATABASE2) or consult the Authenticode timestamp (upstream's timestamp-revocation check is absent). Reconstructed: a dbx match or search error forbids immediately in IsForbiddenByDbx and IsAllowedByDb; IsCertHashFoundInDbx has no RevocationTime output; PassTimestampCheck, IsValidSignatureByTimestamp and IsTimeZero removed (ImageTimestampVerify is then unused). Residue register allocation Rev 2 (lane3): PassTimestampCheck, IsValidSignatureByTimestamp and IsTimeZero are present in source but uncalled, as in the image (they emit no code); behaviour unchanged from rev 1. Rev 3 (lane3): IsForbiddenByDbx keeps upstream's two-branch (search error / found) structure with only the PassTimestampCheck call removed (same code); closer to the image's line layout. Rev 4 (lane3, HLIL-confirmed): the image keeps the RevocationTime plumbing: IsCertHashFoundInDbx has its RevocationTime output (copied from the dbx entry, NULL-guarded) and both callers pass &RevocationTime, which is never read. The Secure Boot decision is unchanged (any dbx match or search error forbids; no timestamp check, dbt never read). IsForbiddenByDbx and IsAllowedByDb match apart from addresses and __LINE__. Rev 5 (lane3): image-proven "(placeholder, ours)" lines (2 + 13 + 14) align every DxeImageVerificationLib.c assert with the image; IsForbiddenByDbx, IsAllowedByDb and DxeImageVerificationHandler byte-exact apart from library-order addresses. No behaviour change. | target code; lane3 session | `f949f14a25`, rev 2 `40c00bfdb6`, rev 3 `66560bed64`, rev 4 `86672b409c`, rev 5 `de47956464` |
| G96 | gce | reconstructed (layout) | user | CsmSupportLib LegacyPlatform.c: the image has 2 more code-free lines before FindAllDeviceTypes and 2 more before GetRoutingTable than upstream 202302 (no missing code); 4 "(placeholder, ours)" lines, positions inferred. FindAllDeviceTypes, GetRoutingTable and TranslatePirq byte-exact Rev 2: placeholder lines at column 0 (no byte change). | target code; lane3 session | `952c809f0c`, rev 2 `1b89d0e94c` |
| G97 | gce | reconstructed (layout) | user | DxeTpm2MeasureBootLib (SecurityStubDxe): image-proven "(placeholder, ours)" lines (1 above Tcg2MeasureGptTable, 41 above Tcg2MeasurePeImage, 22 above DxeTpm2MeasureBootHandler) align every assert with the image; DxeTpm2MeasureBootHandler byte-exact. No code change | target code; lane3 session | `b73e4094cb` |
| G98 | gce | reconstructed (semantic) | user | DxeTpm2MeasureBootLib Tcg2MeasureGptTable (SecurityStubDxe): the partition-array size NumberOfPartitionEntries * SizeOfPartitionEntry is computed once with an overflow check; on overflow the buffer is freed and EFI_OUT_OF_RESOURCES returned, as in the image (upstream 202302 multiplies without a check; not the later upstream CVE-2022-36763 form, which uses SafeIntLib helpers absent from the image). The both-protocols-absent path still asserts and returns EFI_UNSUPPORTED. Rev 2 (lane3): Tcg2MeasurePeImage checks the event allocation size (EventSize + header, as UINTN) against the file-path size for wraparound and returns EFI_OUT_OF_RESOURCES on overflow, as in the image. Rev 3 (lane3): Tcg2MeasurePeImage has no dead `ImageLoad = NULL` initialiser, as in the image, so its DebugAssert line matches (448); one image-proven "(placeholder, ours)" line keeps DxeTpm2MeasureBootHandler's asserts (736/777) in place. Not yet byte-exact (register allocation). | target code; lane3 session | `7b9da65f93`, rev 2 `2cda301c75`, rev 3 `4439879d53` |
| G50 | gce | reconstructed (guess) | none | BaseMemEncryptTdxLib: EnableReadOnlyPageWriteProtect made STATIC, so TdxLib links into CpuDxe without a symbol clash (the image links both; how Google avoided the clash is not visible) | link evidence; lane1 subagent | `4014755de0` |
| G51 | gce | reconstructed (semantic) | review | MpInitLib (MP copies of CpuMpPei/CpuDxe): x2APIC considered only if CPUID.01H:ECX[21]; then fw_cfg `etc/x2apic` (boolean) enables it, the >255 CPUs / APIC ID >= 0xFF rules still force it; without CPU support nothing forces it even above 255 CPUs | target code; not upstream; lane1 subagent | `dedda0b8a5` |
| G52 | gce | reconstructed (semantic) | review | SEV-SNP AP bring-up with known APIC IDs (U31/U32) gated on PvUefi feature bit 21 (`PvUefiSnpKnownApicIdsSupported`, name ours): without it MpInitLib uses the pre-series rule and PlatformPei does not request the list, even if the host offers the GHCB APIC ID list | target code; not upstream; lane1 subagent | `1f7e280d96` |
| G53 | gce | reconstructed (semantic) | none | CpuDxe: CpuSetMemoryAttributes logs a failed MTRR sync to the APs ("%a: %a: StartupAllAPs() Status - %r") | target strings; not upstream; lane1 subagent | `aa45d4eead` |
| G54 | gce | reconstructed (semantic) | critical | SecMain (SecTdxHelper.c): SEC accepts TD memory up to 2 TiB (was 4 GiB) but only UNACCEPTED ranges whose TD HOB ResourceAttribute has bit 28 (0x10000000; macro name ours, same value as PI 1.8 HOT_PLUGGABLE), so the host decides per range what SEC accepts eagerly; ValidateHobList allows the bit (and, apparently by mistake, adds 0x10000000 to the valid ResourceType table; reproduced literally). TdxHelperProcessTdHob exact Rev 2 (lane4): PlatformInitLib BuildResourceDescriptorHobForUnacceptedMemory, as in the image: below 2 TiB, a region the host flags with GCE_RESOURCE_ATTRIBUTE_SEC_ACCEPT (bit 28) is reported as EFI_RESOURCE_SYSTEM_MEMORY with the flag cleared and PRESENT|INITIALIZED|TESTED set; the part at or above 2 TiB, and unflagged regions, stay unaccepted. Replaces upstream's 4 GiB rule. Body instruction-identical to the image; its ASSERT __LINE__ differs (image has another function above it, pending). Rev 3 (lane4): a 32-line "(placeholder, ours)" block above BuildResourceDescriptorHobForUnacceptedMemory reproduces the image's line count for PlatformInitLib/IntelTdx.c (its ASSERT at line 75 as in the image); the function is byte-exact. | target code; not upstream; lane1 subagent | `34cbb4b6df`, rev 2 `2fc62a0d1c`, rev 3 `41dee1d85c` |
| G55 | gce | reconstructed (byte-identical module) | user | PcdCpuNumberOfReservedVariableMtrrs = 0 for the whole build (upstream UefiCpuPkg default 2; upstream OVMF does not set it): the FixedAtBuild cell is 0 in both CpuDxe copies and in PlatformPei in the image. Global [PcdsFixedAtBuild] line in OvmfPkgX64.dsc. MtrrLib reserves no variable MTRRs for the OS. Makes the single-processor CpuDxe copy (FILE_GUID 6490F1C5) byte-identical; found once tools/compare.py compared the duplicate CpuMpPei/CpuDxe copies per FILE_GUID | target data; lane1 | `e0e259b415` |
| B8 | build (defines) | verified (layout) | review | `-D FD_SIZE_2MB -D CSM_ENABLE -D TPM2_ENABLE -D TPM1_ENABLE=FALSE -D CC_MEASUREMENT_ENABLE=TRUE -D NETWORK_ISCSI_ENABLE=FALSE` (Makefile `DEFINES`) | target module set | n/a |
| G5 | gce | reproduced | review | VirtioNetDxe: a NULL library (BASE, constructor `SetNetworkingSupportPcds`; library name ours) reads fw_cfg `etc/networking` into PcdNetworkSupport; VirtioNetEntryPoint installs the driver only when it is TRUE, else returns EFI_REQUEST_UNLOAD_IMAGE. Not upstream's UefiDriverEntryPointFwCfgOverrideLib / b9cb18206a | target code + strings; not upstream | `41241e28dc` |
| G6 | gce | reconstructed (byte-identical) | review | TrEEAcpi: TrEE-era TPM2 ACPI publisher (ancestor of Tcg2Acpi). The .asl is byte-exact (rev 2): the SSDT publishes \_SB.TPM with a fixed TPM CRB MMIO window (OperationRegion TPMR at 0xFED40000, length 0x5000; ACC0, PPRP/PPRQ/LPPR fields), _STA (0 when ACC0 is 0xFF, else 0x0F) and a TCG _DSM dispatching hardware info, Physical Presence and Memory Clear; OEM Table Id "Tpm2Tabl", OEM Revision 0x1000; iasl 20250807 compiles it to the image's 790-byte table, so the baseline no longer overlays it. Rev 3 (lane4): the .c matches the target .efi function for function (AssignOpRegion/PublishAcpiTable/PublishTpm2 out of line, so the binary does carry the TNVS patching logic even though this SSDT has no TNVS region); the installed 52-byte TPM2 table (revision 4, OEM ID "GOOGLE", creator "GOOG") is identical; PublishTpm2 reads TableKey uninitialised before InstallAcpiTable, as the image does. Remaining: TpmMeasureAndLogData (inlining artifact, exact in TdTcg2Dxe) and the library constructor list Rev 4 (lane4): TrEEAcpi.inf lists UefiDriverEntryPoint before DxeServicesLib (our earlier [LibraryClasses] order was a guess; this order reproduces the image's library link order), plus 8 unreferenced placeholder GUIDs (ours; the image proves the AutoGen line count, not the tokens). TrEEAcpi is byte-identical. | target .aml, strings, control flow; not upstream; lane3, lane4 | `d2909ddde5`, `18f30f52dc` (lane4 `3d17cbf687`), `d446c44316` (lane4 `07136c36aa`) `371c9e4950` |
| U-z | backport | ruled-out | n/a | `aca75d3c08` CLANGDWARF common-page-size + `ClangBase.lds` COMMONPAGESIZE (all modules go 4K; target keeps 0x40 except runtime) | upstream 2024-12-06 | - |
| U-w | backport | ruled-out | n/a | `b9cb18206a` virtio-net fw_cfg switch via upstream override lib (target uses Google's own, see G5) | upstream 2024-11-08 | - |
| B6 | build | verified (see B11) | review | Crypto is **BoringSSL** (window `33d1049b1f`..`e88e506969`^, Feb-Apr 2025, `-O0`, C++) under upstream `BaseCryptLib` hash code; PKCS#7/X.509 via host (`PvUefiLib`) | target strings, assert lines, HLIL | - |
| B5 | build | verified | none | Toolchain: LLVM 2026 trunk + NASM 3.x + iasl 20250807 (Dockerfile, `SNAP=`) | inferred from binary | n/a (build env) |
| U2 | backport | observed | review | `6b256cef01` SP800-155 HOBs from fw_cfg | upstream 2024-06-04, Dionna Glaze | - |
| U3 | backport | observed | review | `efaf8931bb` TdTcg2Dxe separator event in RTMRs | upstream 2024-08-06, Min M Xu | - |
| B4 | build | superseded | n/a | FDF: `QemuVideoDxe` kept alongside CSM `BiosVideoDxe` (now part of F1) | module list | - |
| U-x | backport | ruled-out | n/a | `68e37f4578` TdVmcall always outputs R11 | target keeps the `test rax` | - |
| U-y | backport | ruled-out | n/a | `3c73532a8a`, `1d50544aa2` IoLib FIFO rework | no effect on the SEV IoLib variant | - |
| R-x | revert | ruled-out | n/a | full revert of `7012cb73c4` | target still links `DxeCcProbeLib` (see G0) | - |

### B1 - no LTO
- Evidence: with upstream `-Oz -flto` the module loses every `ASSERT_EFI_ERROR` in `AutoGen.c` and
  `DriverEntryPoint.c` (whole-program LTO proves the status constant), and is 9,536 bytes against
  the target's 14,656. Without `-flto` every string matches except the ones explained by R1/G1.
  The `pushq imm; popq reg` idiom in the target confirms `-Oz` is still used.
- Files: `BaseTools/Conf/tools_def.template` (delete `Conf/tools_def.txt` after changing it; edksetup
  only copies the template when the file is missing).
- Not upstream: every later upstream tag (to 202611) keeps `-flto`, so this is Google's own change.
- Verified: EnglishDxe byte-identical with it (plus U4).

### B2 - PcdDebugPropertyMask 0x4F
- Evidence: FixedAtBuild PCD block at RVA 0x3250 in the target: `8000004F` (PrintErrorLevel),
  `0402` (DebugIoPort), `0504` (G1 port), `4F` (PropertyMask), `FFFFFFFF` (FixedDebugPrintErrorLevel).
  0x4F = assert + print + code + clear-memory + bit 0x40 (G1 reset); the deadloop bit 0x20 is clear.
- Files: `OvmfPkg/OvmfPkgX64.dsc`.

### B3 - Csm16.bin
- The CSM16 blob is not in edk2. Extracted from the target's FFS `1547B4F3-3E8A-4FEF-81C8-328ED647AB1A`
  RAW section (131072 bytes). Identifies as SeaBIOS `1.8.2-google`.
- Not source: a reproducer must extract it the same way (or rebuild SeaBIOS 1.8.2-google, source TBD).

### G0 - IsTdxGuest() via TdIsEnabled() (supersedes the first attempt, a full revert of 7012cb73c4)
- Evidence: the target's `IsTdxGuest()` (RVA 0x1b39) is a cached bool around `TdIsEnabled()`
  (CPUID leaf 0 "GenuineIntel", leaf 0x21 "IntelTDX    "; probe at RVA 0x4a2), i.e. the body that
  upstream 7012cb73c4 replaced with `CcProbe()` (work-area read).
- Not a full revert: the target still links `DxeCcProbeLib` (its constructor reads the work area at
  `0x80B000`, RVA 0x2128, called from `ProcessLibraryConstructorList`), so the `CcProbeLib`
  dependency in `BaseIoLibIntrinsicSev.inf` and the `#include` stay. Keeping it also accounts for
  the +18 lines in the module's `AutoGen.c` (ASSERT at 197).
- Line evidence: ASSERT `(Port & 3) == 0` in `TdIoRead32` is at line 221 in the target, 209 upstream.
  The restored body + variables give 219; the remaining 2 lines are a comment (content unknown).
- Files: `MdePkg/Library/BaseIoLibIntrinsic/IoLibInternalTdx.c`.

### U1 - backport 07c49d5d40 (TDVMCALL mask)
- Evidence: target `TdVmCall` (RVA 0x3a0) loads `0xffcc` into RCX before TDCALL; 202302 has 0xffec.
- The neighbouring upstream change 68e37f4578 is **not** present: the target still tests RAX before
  storing R11 (RVA 0x3f6).

### G1 - DebugAssert host report (port 0x504) and reset-on-assert
- Evidence (target `DebugAssert` at RVA 0x1f6f, helper at RVA 0x2047):
  1. Before formatting, call a helper with (FileName, LineNumber): if the port PCD is non-zero and
     `IoRead32(port) != 0`, write via `IoWrite32`: `3`, `LineNumber`, then the last <=256 bytes of
     FileName (length scanned up to 1024), then `0`.
  2. After the normal 0x402 output: if the port is present, `IoWrite32(port, 6)`, `(1)`, `(2)`.
  3. Property mask: 0x10 breakpoint, else 0x20 deadloop, else **0x40: `IoWrite8(0xCF9, 6)` (reset)**,
     then deadloop.
- Shape of the helper, each point from the target:
  - **Not `EFIAPI`**: it takes its arguments in RDI/RSI (SysV, the default for the
    `x86_64-pc-linux-gnu` target), not RCX/RDX.
  - **Not `STATIC`**: as a static it is inlined into `DebugAssert`; the target keeps it out of line.
  - **Defined after `DebugAssert`** (it follows it in the layout), with a prototype before `DebugPrint`.
  - `Length`, `Start` and `Index` are `UINT32` (32-bit compare and `subl`/`cmovb` in the target).
- Line evidence: ASSERT `Format != NULL` in `DebugPrintMarker` is at line 120 in the target, 93
  upstream: 27 lines above it. The prototype is 7; the other 20 are a comment (content unknown).
  The helper body's own line count does not matter (no ASSERT after it in this file is linked).
- The new PCD sits right after `PcdDebugIoPort` in the PCD block, so it is listed right after it in
  the INF `[Pcd]` section.
- Semantics of port 0x504 and of the 3/6/1/2 opcodes are not known (a GCE host channel; QEMU's
  pvpanic is at 0x505, not this). Worth a note in `NOTES-GOOG-EDK2.md` once confirmed.
- Names: `PcdDebugAssertIoPort` (token 0x7f000001 in `OvmfPkg.dec`), `PlatformDebugLibReportAssert`.
- Files: `OvmfPkg/Library/PlatformDebugLibIoPort/{DebugLib.c,*.inf}`, `OvmfPkg/OvmfPkg.dec`.
- Status: verified (byte-identical in EnglishDxe). Helper details that the bytes forced:
  - `UINT32` `Length`/`Start`/`Index` and a separate `CONST CHAR8 *Ptr = FileName + Start` walked
    alongside the index (only this form keeps the 32-bit `cmpl $0x100` of the target).
  - The terminating 0 is written only when the NUL is reached; after 256 bytes the loop returns
    without it (target: the `Index == 256` exit jumps straight to the epilogue).
  - Check first, then write: `if (*Ptr == 0) { IoWrite32 (Port, 0); break; } IoWrite32 (Port, *Ptr);`.
  First commit `791430ce80`, revision `0fbf22e8ec`.

### G2 - second TDVMCALL entry point
- Evidence: target RVA 0x421 is a byte-for-byte copy of `TdVmCall` except the mask immediate
  `0xffffffcc`. It is not called from `EnglishDxe`; it is kept because a nasm object's `.text` is one
  section. No upstream tag contains this mask.
- Name `TdVmCallGce` is ours. Callers (to name it properly) are in other modules: TODO.
- Files: `MdePkg/Library/BaseLib/X64/TdVmcall.nasm`.

### G3 - SafeString.c +7 lines
- Evidence: every ASSERT in `SafeString.c` seen in `Shell` and `DxeCore` is +7 relative to 202302
  (126->133, 234->241, ... 2881->2888), so 7 lines were inserted above line 106 (includes and the
  `SAFE_STRING_CONSTRAINT_CHECK` macro). Upstream has no later change to this file that adds lines.
- Applied as a 7-line comment after the `#include`. To do: compare the macro's output in a module
  that uses it (format string and `__func__` vs `__FUNCTION__`) to find what the lines actually are.

### U4 - backport a257988f59 (CLANGDWARF -Wl,-z,notext)
- Evidence: without it the target's `.data` starts 0x40 later than ours (all of `.data` shifted, the
  gap is the ELF `.dynamic` region, which GenFw leaves zero in the PE). `-z notext` adds `TEXTREL`
  and `FLAGS` to `.dynamic` and makes the layout identical; EnglishDxe then matches byte for byte.
  This is the upstream change in 202305+ (`DEFINE CLANGDWARF_IA32_X64_DLINK_FLAGS ... -Wl,-z,notext`).
- Tested and not needed: `-z now`, `-z relro`, `--hash-style`, `--build-id` (no layout effect);
  `-z pack-relative-relocs` changes the relocations (ruled out).
- Note: experiments on link flags must edit `Conf/tools_def.txt` before the trailing CR (CRLF file);
  appending after the CR is silently ignored.

### B5 - toolchain
- Clang: see Toolchain findings. Pinned as a Chromium prebuilt snapshot (`make fetch-clang SNAP=...`),
  which is the same LLVM trunk codegen as Google's internal toolchain at that revision.
- NASM 3.x: the target encodes `rep insw`/`rep outsw` (in `IoFifoSev.nasm`) as `66 f3 6d/6f`. NASM
  2.13-2.16.03 emit `f3 66`; NASM 3.00, 3.01 and 3.02 emit `66 f3`. (YASM 1.3.0 also emits `66 f3`
  but cannot assemble upstream edk2, e.g. `DisablePaging64.nasm`, so it is ruled out.) Built from the
  checksum-verified release tarball in the Dockerfile.
- iasl 20250807: compiled ACPI tables carry Creator ID `INTL`, Creator Revision `0x20250807` (seen in
  RamDiskDxe's SSDT RAW section; only that field and the checksum differed with Ubuntu's 20200925).
  Built from the checksum-verified ACPICA release tarball into `/opt/iasl/bin`, selected with
  `IASL_PREFIX` (Makefile).

### U5 - adapted backport 9ccf8751a7 (NASM 3 push fix)
- Why: with NASM 3.x (B5) the 202302 tree fails to assemble `UefiCpuPkg/.../X64/Xcode5ExceptionHandlerAsm.nasm`
  ("instruction not valid with 32-bit operand size" on `push strict dword`). Google builds with
  NASM 3.x, so its tree must carry a fix; upstream's is this commit (on the renamed
  `ExceptionHandlerAsm.nasm`). `push strict qword imm` assembles to the same `68 imm32` bytes.
- Status: applied; to verify against a module that links the exception handler stubs (DxeCore, CpuDxe).

### B6 - crypto is BoringSSL (corrected; first read was "no OpenSSL crypto")
- First pass found no OpenSSL markers and concluded there was no in-guest crypto library. Wrong:
  `SecMain`, `SecurityStubDxe`, `Tcg2Dxe`, `Tcg2Pei` contain BoringSSL: `sha256.cc.inc`, `sha512.cc.inc`,
  `md32_common.h` and BoringSSL's assert expressions. PKCS#7 and X.509 are not in-guest:
  `PvUefiPkcs7GetSigners`, `PvUefiX509GetTbsCert`, `PvUefiAuthenticodeVerify` from a `PvUefiLib`
  (`PvUefiLib.c`) linked into the patched modules. Only hashing stays in the guest.
- Structure (from the SecurityStubDxe HLIL): the edk2 side is upstream CryptoPkg's `BaseCryptLib`
  hash code, e.g. `Sha256Final` (target `sub_411424`: NULL checks, then `SHA256_Final`), compiled with the
  normal flags. Beneath it, BoringSSL's OpenSSL-compatible API (`SHA256_*` wrappers returning 1, e.g.
  `sub_4076a0`) and the `BCM_*` FIPS-module functions (`BCM_sha256_final` = `sub_407af0`), compiled as
  C++ (SysV calling convention, `.cc.inc` sources) and **unoptimized** (`-O0`: locals spilled to the
  stack, frame-pointer loads, chained `jmp`s), presumably by `[BuildOptions]` in Google's library INF.
- BoringSSL revision, from ASSERT lines (edk2 `DebugAssert` keeps `__FILE_NAME__`/`__LINE__`):
  `sha256.cc.inc:83 md_len % 4 == 0`, `sha512.cc.inc:95 sha->md_len == 48` (=`BCM_SHA384_DIGEST_LENGTH`),
  `sha512.cc.inc:203 md_len % 8 == 0`, `md32_common.h:131 n < block_size`. All four hold exactly for
  BoringSSL from `33d1049b1f` (2025-02-03, "Switch the license to Apache 2.0") up to but excluding
  `e88e506969` (2025-04-30, "Rewrite crypto_md32_* with templates"): 197 first-parent commits. To narrow
  further once the library builds (function-level compare of the linked BoringSSL code).
- Clone: `research/goog-edk2/boringssl` (github.com/google/boringssl).
- Done: B10, B11, B12 (and F2 rev 2 makes `GCE_CRYPTO=TRUE` the default).
  Affects `SecMain` (SHA-384 for early TDX measurement), `SecurityStubDxe` (Authenticode hashes),
  `Tcg2Pei`/`Tcg2Dxe` (`HashInstanceLibSha1/256/384/512`), `TdTcg2Dxe` (SHA-384, RTMR extends).
- (Upstream's OpenSSL 1.1.1 also fails to compile under CLANGDWARF on a Linux host with any clang
  tested: `stdatomic.h` -> `stdint.h` clashes with OpenSSL's UEFI `int64_t` typedefs. Moot here.)

### U6 - backport 9389b9a208 (TD_RETURN_DATA field order)
- Evidence: `GetTdInfo` (TdxLib, linked into ~29 modules) in the target reads offset 0x3c of the
  TDINFO return data into the first variable (`mTdMaxVCpuNum`) and 0x38 into the second, i.e. the
  struct has `NumVcpus` first, as the TDX spec defines R8 (`[31:0]` NUM_VCPUS, `[63:32]` MAX_VCPUS)
  and as upstream fixed it. A real bug fix in Google's tree.
- Status: applied; Metronome's `GetTdInfo` matches exactly.

### G4 - second TDCALL entry point (TdCall.nasm)
- Evidence: in modules that link `TdCall` (e.g. Metronome, target RVA 0x478) a copy of `TdCall`
  follows it with one change: a fifth input loaded into R9 from the first stack argument, and the
  results pointer taken from the second. No upstream tag has it. Not called from Metronome (kept
  because a nasm object's `.text` is one section); callers elsewhere will name it. Our name `TdCallGce`.
- Status: applied; matches in Metronome.

### B7 - dynamic PCD set (applied: both PCD databases identical)
- Method: edk2 numbers dynamic PCDs by sorting `<TokenSpaceGuidCName>.<TokenCName>`
  (PlatformAutoGen `SortDynamicPcd`), DynamicEx last. `tools/pcdslots.py` aligns the target's
  databases with ours (named from AutoGen.h) and, for every extra token, lists the DEC-declared PCDs
  whose name sorts into its slot with the right type and default. `tools/pcdusers.py` finds, in the
  target's code, the modules that read or write each token (`pushq $TOKEN; popq %rcx; callq W` under
  `-Oz`, with W a PcdLib wrapper ending in `jmpq *OFF(%rax)`; OFF gives Get8/16/32/64/Bool/Set...).
  A PCD only enters the database if some module's INF lists it, so each is listed in the INF of a
  module the target shows consuming it (in the right phase: PEI if any PEIM uses it).
- Defaults changed: `PcdVideoHorizontalResolution`/`VerticalResolution` 1920x1080 (upstream
  1280x800); `PcdPciMmio64Size` 0x20000000000 (upstream 0 with CSM); `PcdTpm2HashMask` 0x7 (DEC 0x1f).
- Made dynamic (upstream PCDs): `PcdTpm2InitializationPolicy`, `PcdTpm2ScrtmPolicy`,
  `PcdTpm2SelfTestPolicy` (PEI 18-20, read by Tcg2Pei); `PcdPciDisableBusEnumeration` (DXE 49, read
  by PciBusDxe and QemuFwCfgAcpiPlatform).
- SVSM vTPM (PEI 14 U64, 15 U8=0xFF, read/written by the Tcg2 modules): `PcdSvsmVTpmBufferPtr`,
  `PcdSvsmVTpmPresence` from upstream `e868ece3c7` (DEC hunk only; listed in Tpm2DeviceLibDTpm.inf
  until the U11 backport brings the real consumers).
- GCE-only PCDs. Names and DEC token values are ours, chosen to sort into the image's slots (the
  image has no names); the consumers' code comes with each module's reconstruction:

  | Slot | Type, default | Evidence in the target | Our name (DEC), listed in |
  |---|---|---|---|
  | PEI 6, 7 | U64, 0 | GCE PlatformPei sets 0x1600000 / 0x20000 (`AmdSev.c`, `IntelTdx.c`, `PcdSet64S`): PvUefiLib's fixed request region; DxeIpl reads them with `PcdGhcbBase`/`Size` and maps all four shared | `PcdPvUefiRequestBase`/`Size` (MdeModulePkg), PlatformPei.inf, DxeIpl.inf |
  | PEI 32 | BOOL, FALSE | written by PciHostBridgeDxe, read by QemuFwCfgAcpiPlatform; in the PEI database | `PcdPciMmio64GoogFlag` (OvmfPkg), PlatformPei.inf |
  | DXE 41 | BOOL, FALSE | GCE `QemuFwCfgDxe.c` constructor: fw_cfg `etc/csm-boot` (1 byte); read by BdsDxe, UiApp | `PcdCsmBoot` (MdeModulePkg), QemuFwCfgDxeLib.inf |
  | DXE 42 | BOOL, TRUE | same constructor: fw_cfg `etc/disable-csm` (logs "etc/disable-csm : %d") | `PcdCsmEnable` (MdeModulePkg), QemuFwCfgDxeLib.inf |
  | DXE 48 | U32, 0 | same constructor: fw_cfg `goog/early-pci`; read by PciBusDxe | `PcdGoogEarlyPci` (MdeModulePkg), QemuFwCfgDxeLib.inf, PciBusDxe.inf |
  | DXE 55, 56 | BOOL, TRUE | SmbiosPlatformDxe clears both, then sets them while installing tables; SmbiosDxe branches on them | `PcdSmbiosGoogFlag1`/`2` (MdeModulePkg), SmbiosPlatformDxe.inf |
  | DXE 70 | BOOL, FALSE | VirtioNetDxe reads and writes it (G5) | `PcdNetworkSupport` (OvmfPkg), VirtioNet.inf |

  FixedAtBuild (rev 3): `PcdOvmfPvUefiSharedMemSize` = 0x20000 (UINT64; name from PvUefiLib's ASSERT
  `sizeof (PVUEFI_REQUEST_V1) <= _gPcd_FixedAtBuild_PcdOvmfPvUefiSharedMemSize`) and, adjacent to it in
  every PvUefiLib user, `PcdOvmfPvUefiSharedMemBase` = 0x1600000 (name ours), in OvmfPkg.dec for G21.
  Consumers list them under `[Pcd]` and read them with `PcdGet64` (a load of the `_gPcd_FixedAtBuild_`
  constant, as in the image), not `FixedPcdGet64` (which folds to an immediate).

  The constructor writes 41/42/48 once in every module that links `QemuFwCfgDxeLib` (BdsDxe, Ip4Dxe,
  PciHostBridgeDxe, QemuFwCfgAcpiPlatform, QemuKernelLoaderFsDxe, QemuRamfbDxe, SmbiosDxe,
  SmbiosPlatformDxe, Tcg2Dxe, UefiPxeBcDxe, VirtioNetDxe), so the library is GCE-patched (new ledger
  entry when reconstructed).
- Result: PE-identical modules 29 -> 41, FFS-identical 36 -> 47, baseline blob count 87 -> 75.

### F1 - FD/FV layout (FDF and the DSC parts it needs)
- Method: `tools/fdlayout.py` dumps every FV, FFS file (GUID, type, attributes, size, UI) and section
  tree; the target dump is diffed against our build's. After F1 + B8 the file order, types,
  alignment attributes and section structure match in every FV, except the four no-source modules
  (behind `GCE_BLOBS`) and `VirtioNetDxe`'s depex (G5).
- FD: `FD_SIZE_2MB` geometry (base 0xFFE00000), but no NV variable store: `FVMAIN_COMPACT` at offset 0
  (upstream: `$(VARS_SIZE)`), the following 0x20000 erased, `SECFV` at `$(SECFV_OFFSET)` 0x1CC000.
- FV names, APRIORI PEI (`PcdPeim`) and APRIORI DXE (DevicePath, Pcd, AmdSev, Tdx, FvbServices) are upstream.
- PEIFV: `PvUefiPei` after the UP `CpuMpPei`, before the TPM PEIMs.
- DXEFV: `PvUefiRuntimeDxe` where upstream has `SecureBootConfigDxe` (absent); `QemuVideoDxe` after the
  CSM block (upstream builds it only without CSM; the DSC component guard is removed too);
  no `VariableRuntimeDxe`; `GSetup` after `FaultTolerantWriteDxe`; TPM DXE set is `Tcg2Dxe`, `TrEEAcpi`,
  `Tcg2PlatformDxe` (no `Tcg2ConfigDxe`).
- Rules: `[Rule.Common.SEC]` has `Align=Auto` (target `SecMain` FFS is 128-byte aligned with a pad
  section, which also sets the SECFV alignment attribute).
- The GCE modules all carry `VERSION` "0.1" (upstream modules "1.0"/"4.0").

### F2 - reproduction switches (scaffolding)
- `GCE_BLOBS` (default FALSE): include `GooglePkg/*` and `TrEEAcpi` INFs. Plan (pending a decision):
  binary INFs over files extracted at build time from the published image, so nothing of Google's
  is redistributed.
- `GCE_CRYPTO` (default FALSE): map `BaseCryptLib` (common, runtime, PEIM, and SecMain's `SecCryptLib`)
  to `BaseCryptLibNull`, so every module builds and lands in the FD until the BoringSSL-backed
  `BaseCryptLib` (B6) exists. The crypto-using modules (`SecMain`, `SecurityStubDxe`, `Tcg2*`,
  `TdTcg2Dxe`) differ while it is FALSE.

### F3 - runtime drivers at 4K
- Evidence: target `DXE_RUNTIME_DRIVER` modules have `SectionAlignment`/`FileAlignment` 0x1000; every
  other module 0x40. At 202302 CLANGDWARF's `-z max-page-size=0x40` clamps the DSC's
  `-z common-page-size=0x1000`, so Google's runtime option must raise the max page size. With
  `-z common-page-size=0x1000 -z max-page-size=0x1000`, `CapsuleRuntimeDxe` and
  `MonotonicCounterRuntimeDxe` become identical and EnglishDxe stays identical. The exact flag text
  cannot be recovered from the bytes.
- Ruled out: upstream `aca75d3c08` (switches CLANGDWARF and `ClangBase.lds` to `COMMONPAGESIZE`) makes
  every module 4K-aligned, unlike the target.

### B8 - DSC feature defines
- From the module set: CSM on, TPM2 on, TPM1 off (no `TcgPei`/`TcgDxe`/`Tcg12ConfigPei`),
  `CC_MEASUREMENT_ENABLE` on (`TdTcg2Dxe`), iSCSI off (no `IScsiDxe`; OVMF's default is on), IPv6/TLS/HTTP
  off (OVMF defaults), FD 2 MB. Secure Boot: `SecureBootConfigDxe` is absent but `SecurityStubDxe`
  carries the (PvUefi-patched) `DxeImageVerificationLib`, so Google's `SECURE_BOOT_ENABLE` is
  effectively on for libraries; left off for now (it pulls crypto), to settle with B6.

### G5 - VirtioNetDxe networking switch
- Reproduced (`41241e28dc`, VirtioNetDxe FFS byte-identical). A NULL library linked into VirtioNetDxe
  only (BASE, constructor `SetNetworkingSupportPcds`, the image's name; library and file names ours)
  reads the fw_cfg boolean `etc/networking` and sets PcdNetworkSupport ("[network] ..." logs).
  VirtioNetEntryPoint installs the driver only when PcdNetworkSupport is TRUE and otherwise returns
  EFI_REQUEST_UNLOAD_IMAGE. The constructor is BASE-style (no arguments at the call site, a 6-line
  AutoGen prototype). The image's depex comes from QemuFwCfgDxeLib and UefiDriverEntryPoint (the earlier
  note crediting UefiDriverEntryPointFwCfgOverrideLib was wrong). Upstream's later `b9cb18206a`
  (`opt/org.tianocore/VirtioNetSupport`) is a different mechanism.

### G6 - TrEEAcpi
- `SecurityPkg/Tcg/TrEEAcpi/TrEEAcpi.inf` (debug path in the image), `VERSION` 1.0, OEM ID `GOOGLE`, a
  trailing RAW `.aml` (TPM SSDT), message `No TPM2 DTPM instance required!` (as in upstream
  `Tcg2Acpi`). No upstream revision has this path. No source; behind `GCE_BLOBS`.

### F4 - interim binary stand-ins
- Binary INFs (`GooglePkg/{PvUefiPei,PvUefiRuntimeDxe}` (GSetup until G20), `SecurityPkg/Tcg/TrEEAcpi`)
  and FDF rules `PEIM.BINARY`, `DXE_DRIVER.BINARY` (with `RAW ASL |.aml`), `DXE_RUNTIME_DRIVER.BINARY`.
  `make blobs` (run by `make build`) extracts their PE32/depex/aml sections and `Csm16.bin` from
  `TARGET_FD`; the files are gitignored. GCE modules carry `VERSION` 0.1 (TrEEAcpi 1.0), reproduced
  via `VERSION_STRING`.
- Verified: the FFS GenFds builds for PvUefiRuntimeDxe, GSetup, TrEEAcpi and Csm16 are byte-identical
  to the target's. PvUefiPei (PEIFV, XIP-rebased) differs by 15 bytes, presumably relocation
  fixups from a different load address (the PEIFV contents before it differ); unverified.
- Each stand-in is a gap in the from-source goal (README "Goal"); remove its line from
  `extract-blobs.py` and replace the INF once its source is reconstructed.

### B9 - link order of the module's own code
- Evidence: in every GCE module the library code comes first and the module's own code last. That
  is what edk2 gives for single-module builds (`build -m`): the module's `.lib` is last in
  `static_library_files.lst`. Full-platform builds put it first (the AutoGen worker evaluates the
  module's `SourceFileList`, which registers its static-library target, before `LibraryAutoGenList`).
  Unchanged on upstream master. With the order reversed, a full build reproduces exactly the
  per-module results (29 identical).
- Patch: `AutoGenWorker.py` touches `Ma.LibraryAutoGenList` before `Ma.SourceFileList` for driver
  modules. Whether Google patched BaseTools or runs per-module builds (e.g. one Blaze action per
  module) cannot be told from the bytes; this is the minimal equivalent.
- Ruled out: the same reordering in `build.py`'s `ModuleCodaFile` loop (no effect; the order is set in
  the worker processes).

### U9, U10 - ResetVector (SVSM CAA, APIC page table): ResetVector now byte-identical
- The target ResetVector (RAW FFS `1BA0062E...` at the top of SECFV) was 16 bytes longer. Parsing its
  metadata tables:
  - SEV metadata (`ASEV`): 6 sections vs 5. Extra `SVSM_CAA` at 0x80F000 (4K); the following
    `SNP_SEC_MEM` starts at 0x810000. That is upstream `5a67a2efa7` (SVSM Calling Area). Adapted: only
    the SVSM CAA parts (MEMFD page, PCDs, metadata section, `SNP_SEC_MEM_BASE_DESC_3`); dropped the
    kernel-hashes section and `PcdBootRestrictToFirmware` (other upstream commits; OvmfPkgX64 has no
    launch-secret region, and the target has no kernel-hashes section) and the AmdSev FDF hunk.
  - TDX metadata (`TDVF`): the first TempMem region is 0x811000/0xF000 (ours 0x810000/0x10000), i.e.
    `PcdOvmfSecPeiTempRam` at MEMFD 0x011000 with a 4K page before it. That is upstream `f0ed194236`'s
    OvmfPkgX64 MEMFD change (`PcdOvmfSecApicPageTable` at 0x010000). Adapted: AmdSev/Bhyve hunks dropped.
- With both, the ResetVector and its FFS are byte-identical to the target.
- `f0ed194236` also adds `SecMapApicBaseUnencrypted()` to SecMain using `CpuPageTableLib`; GCE's code is
  different (G7). Upstream's DSC prerequisites for that (`c6e655743f`, `55bee4a9de`, the
  `CpuPageTableLib` mapping) are therefore not needed and were not kept.
- Both are SEV-SNP changes (Google's single image serves SNP and TDX); both are in the measured
  boot path of a TD: the TDVF metadata defines the memory the TDX module accepts/measures at launch.

### G7 - SecMapApicBaseUnencrypted
- Evidence: target SecMain (RVA `fffdbaad` in the HLIL export) calls `SevEsIsEnabled`, then
  `GetLocalApicBaseAddress`, reads the work area's `EncryptionMask` (0x80B014), walks CR3
  (PML4 -> PDPT -> PD by the APIC address), fills 512 entries at 0x810000 from the PDE (base, RW, P),
  clears the encryption bit on the APIC page and writes `0x810003` into the PDE, then flushes the TLB.
  No `PageTableMap()` call; no `CpuPageTableLib`.
- Reconstruction: same calls and order, same per-iteration reloads of the PDE and of
  `EncryptionMask` (the target re-reads them through pointers inside the loop), bitfield RW/P stores.
  Remaining codegen differences: the target applies `& ~0xFFF` to the inverted mask (ours to CR3,
  clang reassociates), and keeps `&PageTable[Index]` in a register. Revisit when SecMain is
  byte-comparable (needs the BoringSSL `BaseCryptLib`, B6).
- `SecMain.inf` drops `CpuPageTableLib`.

### B10 - CryptoPkg CRT shims usable from C++
- `CrtLibSupport.h` wrapped in `extern "C"` for C++: without it BoringSSL's `memcpy`/`memset` (mapped
  to edk2 `CopyMem`/`SetMem` by the shim) resolve to C++-mangled symbols and the link fails.
- `typedef CHAR16 wchar_t;` guarded with `#ifndef __cplusplus` (`wchar_t` is a C++ keyword).
- `#define assert(expression)` (empty) becomes `ASSERT(expression)`: BoringSSL asserts are in the image
  as edk2 ASSERTs, and the double expansion explains `sha->md_len == 48` (the source says
  `BCM_SHA384_DIGEST_LENGTH`). With the empty assert, `BCM_sha384_final` and the `md32_common.h:131`
  assert differ; with ASSERT they match.
- How GCE's shims look exactly is unknown; these are the minimal changes that reproduce the bytes.

### B11 - BoringSslLib and BaseCryptLibBoringSsl
- `CryptoPkg/Library/BoringSslLib`: submodule `boringssl` (github.com/google/boringssl) pinned at
  `7df46880ad` (2025-04-30). Building both window ends (`33d1049b1f` and `7df46880ad`) gives identical
  crypto functions, so these modules cannot narrow the revision further and any revision in the
  window reproduces them; release tag `0.20250415.0` (40 commits before the pin) is a natural
  candidate for what Google vendored.
- Sources: `BcmSha.cc` (our TU: `#include`s `fipsmodule/sha/sha1|sha256|sha512.cc.inc`; upstream `bcm.cc`
  includes every fipsmodule source and needs C++ standard headers UEFI lacks; whether GCE compiled
  `bcm.cc` whole is open: link order of the BCM functions may tell), `crypto/sha/sha1|256|512.cc`
  (public API), `crypto/mem.cc` (`OPENSSL_cleanse`, used by one-shot `SHA384()`; the target's
  `OPENSSL_cleanse` is exactly mem.cc at -O0 with `OPENSSL_NO_ASM`).
- Flags: `-O0 -fno-exceptions -fno-rtti`, BoringSSL include dirs before CryptoPkg's (both have
  `openssl/*.h`), `OPENSSL_SYS_UEFI BORINGSSL_NO_CXX OPENSSL_NO_ASM OPENSSL_NO_FILESYSTEM
  OPENSSL_NO_POSIX_IO OPENSSL_NO_SOCK OPENSSL_NO_THREADS_CORRUPT_MEMORY_AND_LEAK_SECRETS_IF_THREADED
  OPENSSL_SMALL`, forced include `BoringSslUefi.h`.
- Shims (`BoringSslLib/Include`): `inttypes.h`; `stdarg.h` (SysV builtins: CrtLibSupport maps `va_*` to
  edk2's MS-ABI `VA_*`, invalid in BoringSSL's SysV C++ functions; `vsnprintf` declared, never defined,
  its users are garbage-collected); `errno.h` (`ENOMEM`).
- **`BSSL_CHECK` compiled out** (`BoringSslUefi.h` redefines it empty): the target's `sha256_final_impl`
  has no `md_len <= 32` check and no `abort()` exists in the image, although `BSSL_CHECK` is an
  unconditional abort in every BoringSSL revision since 2023 (`b8e012e1f`). An empty `abort` macro does
  not reproduce it (clang -O0 still emits the compare). So GCE's build drops BoringSSL's always-on
  runtime checks; here the checked values are internal constants, but it is a deliberate deviation
  from BoringSSL's hardening. GCE's mechanism is unknown.
- `CryptoPkg/Library/BaseCryptLibBoringSsl`: upstream `Hash/CryptSha1.c`, `CryptSha256.c`, `CryptSha512.c`
  plus `BaseCryptLibNull` for everything else (forwarding `InternalCryptLib.h`). Which non-hash
  `BaseCryptLib` functions GCE's library has (vs PvUefi host calls) is open until SecurityStubDxe
  (Secure Boot path, PvUefi patches) is reconstructed.
- Layout (rev 2): in GCE's image the BoringSSL code is the public wrappers (`sha1/256/512.cc`, in that
  order, after `mem.cc`) followed by the FIPS-module SHA code ordered SHA-256, SHA-512, SHA-1 (clang -O0
  emits in definition order; upstream `bcm.cc` includes them alphabetically, so GCE did not compile
  `bcm.cc` as is). `BcmSha.cc` includes `sha256`, `sha512`, `sha1` in that order and is listed last in
  `BoringSslLib.inf` (edk2 archives a library's objects in INF `[Sources]` order, not sorted; an
  earlier guess that the file name controls it was wrong). All 48 BoringSSL function offsets in
  Tcg2Dxe then match the target relative to `SHA1_Init`.
- Verified: all BoringSSL and BaseCryptLib/HashInstanceLib functions linked in SecMain (12),
  Tcg2Pei (61), Tcg2Dxe (62) and TdTcg2Dxe (17) are byte-identical to the target.

### B12 - no SM3 hash instance
- The target's Tcg2Pei/Tcg2Dxe contain `HashInstanceLibSha1/256/384/512.c` but no
  `HashInstanceLibSm3.c` and no `Sm3*` functions; upstream's OVMF DSC adds the SM3 instance.
  Removed from `OvmfTpmComponentsPei.dsc.inc`/`OvmfTpmComponentsDxe.dsc.inc`; Tcg2Dxe's function set
  then matches (374 functions).

### B13 - BaseCryptLib public-key functions go to the host; Secure Boot libraries on
- With `SECURE_BOOT_ENABLE=TRUE` our SecurityStubDxe links `DxeImageVerificationLib`, and 233 of 253
  functions match the target exactly, including `HashPeImage`/`HashPeImageByType`. So GCE's
  SecurityStubDxe links `DxeImageVerificationLib` (the target is 191 KB, ours without it 28 KB).
- The non-matching crypto functions are `AuthenticodeVerify`, `Pkcs7GetSigners`, `Pkcs7FreeSigners`,
  `X509GetTBSCert` (BaseCryptLibNull stubs in ours). In the target (HLIL) they keep upstream's
  signatures and argument checks but delegate to the host:
  - `AuthenticodeVerify` (`sub_41152b`): `gRT->GetTime`, then `PvUefiAuthenticodeVerify(..., &Time)`; on
    failure `DEBUG "AuthenticodeVerify failed, Status = %r"`, returns FALSE.
  - `Pkcs7GetSigners` (`sub_4116b2`): upstream checks (`P7Length <= INT_MAX`, non-NULL outputs), upstream
    PKCS#7 wrapping (`sub_4115d3`, presumably `WrapPkcs7Data`), then `PvUefiPkcs7GetSigners`.
  - `X509GetTBSCert` (`sub_411855`): upstream checks, then `PvUefiX509GetTbsCert`.
  So GCE modified CryptoPkg's own Pk sources (not `DxeImageVerificationLib`) to call `PvUefiLib`.
- Reconstruction is blocked on `PvUefiLib` (no source; GooglePkg). Once it exists: a
  `BaseCryptLibBoringSsl` with these Pk files over `PvUefiLib` instead of the Null stubs.
- `SECURE_BOOT_ENABLE`: a full build with it on changes no identical module or FFS. But it also adds
  `-D SECURE_BOOT_FEATURE_ENABLED`, which makes PlatformPei call `PlatformInitEmuVariableNvStore`, whose
  strings are absent from the target's PlatformPei. Either GCE builds without `SECURE_BOOT_ENABLE` and
  adds `DxeImageVerificationLib` to SecurityStubDxe directly, or GCE's PlatformPei patch drops that call
  (there is no NV store to copy). Open; decide with the PlatformPei/SecurityStubDxe reconstruction. Not
  enabled yet.

### G20 - GSetup from source
- Evidence: UTF-16 strings + HLIL (Binary Ninja). Cert table 6x{EFI_GUID; CHAR16 *Name; UINT32 Attrs},
  attrs 0x67 (KEK/db/dbx, append), 0x03 (MokList/MokListX), 0x27 (PK, set last). SignatureOwner GUID
  d281fad2-8d88-47a4-9792-5baa47bb1b89; MOK owner 605dab50-e046-4300-abb6-3dd810dd8b23.
- Behaviour: locate `EFI\Google\GSetup` on an ESP; enroll KEK/db/dbx/MokList/MokListX, then PK, from
  per-type subdirectories (EFI_SIGNATURE_LIST + AUTH_2 wrapping); set up Boot####/BootOrder from the
  `Boot` descriptor file; delete Boot0064; reboot. Exits SECURITY_VIOLATION if PK is already set.
- Files: `GooglePkg/Application/GSetup/{GSetup.inf,GSetup.c}`; `OvmfPkgX64.dsc` [Components] and
  `OvmfPkgX64.fdf`, both unconditional (no longer under `GCE_BLOBS`).
- Status: WIP, near. `a0bc8d210b` splits GSetup into one .c per function with external `EFIAPI`
  helpers ([Sources] in the target's .text order), dropping the `-fno-inline` crutch: function layout
  matches the target and 9/15 application functions are byte-identical (`make asmdiff MOD=GSetup`:
  target 7462 insns, built 7427, 6346 matching). Remaining differences are optimizer decisions
  (constant hoisting of EFI error codes, register allocation, cold-block placement). Playbook:
  `tools/reconstruct-module.md`, per-function diff `tools/fndiff.sh`, decode `tools/gsetup-recon.md`.
- GSetup removed from `tools/extract-blobs.py`; tracked in `baseline-blobs.txt` until IDENTICAL.

### U11 - SVSM series (observed; parked)
- Parked 2026-12-22: cross-cutting and adapted by Google per function; work proceeds module by module.
  Modules whose only differences are SVSM/SNP library functions wait for it.
- Evidence: `AmdSvsmLib.c`, `SnpPageStateChangeInternal.c` in SecMain, PlatformPei, AmdSevDxe,
  IoMmuDxe, FvbServicesRuntimeDxe, SecurityStubDxe, TpmMmioSevDecryptPei; PlatformPei asserts
  `ApicIds != NULL` (upstream `4bd3b5ab13`, APIC IDs from the hypervisor); Tcg2* print
  "Found SVSM vTPM" / "Unable to allocate SVSM vTPM buffer" (`e868ece3c7`); PCD slots 14/15 (B7).
- Upstream: Tom Lendacky's series of 2024-03-08 (24 commits, `c212fec9cf`..`0afb874349`, in
  edk2-stable202405; `5a67a2efa7` already carried as U9), the vTPM series of 2024-06/12
  (`70f806ec23`, `fa74200c92`, `458198aa49`, `40b4e190d3`, `87d4cdd09e`, `e868ece3c7`, `06b2f9dc43`),
  possibly `c2d8e92367` (2025-03).
- Selective, not a sync: `tools/fileversion.py` puts PlatformPei `MemDetect.c` at the 202302 layout
  (not the 2024 memory rewrites) while `AmdSev.c` only matches post-SVSM revisions (17/24 ASSERT
  expressions; lines GCE-shifted). A straight cherry-pick stops at `5bdb091133` (MpInitLib: 37
  upstream commits in between). Plan: per file, find the revision with `tools/fileversion.py`, take
  the minimal prerequisites, adapt.
- Per-file revision (first pass, `tools/fileversion.py`, target ASSERT sites):

  | File | Sites | Closest upstream revision | Confidence |
  |---|---|---|---|
  | OvmfPkg/PlatformPei/MemDetect.c | 23 | edk2-stable202302 (+GCE edits) | good |
  | OvmfPkg/PlatformPei/AmdSev.c | 24 | post-SVSM (>= 2024-03-08, `4bd3b5ab13`); 17/24 expressions, lines GCE-shifted | good |
  | BaseMemEncryptSevLib X64/SnpPageStateChangeInternal.c | 2 | 1 exact only from `20f24c0f67`/`3b0d834db2` (2025-07/08 SNP cache-line eviction) | weak |
  | AmdSvsmLib.c, Pei/DxeSnpSystemRamValidate.c, PeiDxeVirtualMemory.c, CcExitVcHandler.c, MpInitLib X64/AmdSev.c | 1-2 each | undetermined | none |

  ASSERT evidence is too thin for the libraries; next step is per-function comparison against
  candidate revisions (build the library at a revision, `make fnmatch`).
- Transplant test (`0afb874349` versions of BaseMemEncryptSevLib, AmdSvsmLib, Register/Amd headers
  into a scratch branch): needs `IS_ALIGNED` from Base.h (`836042ffd8`, 2023-03-22, with prerequisite
  `d6107c593b` and companions `583f1aba8b`, `12d3d60f51`). The target says Google did **not** take that
  series: its AmdSevDxe ASSERT texts are the expansion of AmdSevDxe.c's local
  `IS_ALIGNED(x, y) ((((x) & ((y) - 1)) == 0))`, which `12d3d60f51` removes. And the target's
  `SnpPageStateChangeInternal.c` ASSERTs sit one line below the 202302 file's (40/64 vs 39/63), not at
  the 2024 rework's lines. So U11 is an adapted, function-by-function backport onto the 202302 files,
  not a transplant. (The new `ALIGN_VALUE` of `836042ffd8` also does not fix G8.)

### U12 - CLANGDWARF HII resource sections
- Symptom: target LogoDxe has a 12 KB `.rsrc` (the logo HII package); ours had none. In
  edk2-stable202302 CLANGDWARF uses build-rule family CLANGGCC, for which `[Hii-Binary-Package.UEFI_HII]`
  has no output file, and `RC_PATH` is `llvm-rc` with objcopy flags, so the HII step never runs.
- Fix: the three upstream commits of 2023-05-09 (Rebecca Cran), adapted to the IA32/X64 definitions
  this tree has. The Chromium clang snapshot ships `llvm-objcopy`. LogoDxe is byte-identical after it.

### G8 - VirtioLib ring alignment (observed)
- VirtioRngDxe is 109/110 functions exact; the odd one is `VirtioRingInit`, whose target code computes
  the used-ring start as `pad = (Base - ptr) & 0xFFF; ptr += pad` with every avail pointer
  re-derived from `Base`. Tried `ALIGN_POINTER`, `ptr += ((UINTN)Base - (UINTN)ptr) & 0xFFF`: closer,
  still register-allocation differences. The extra ~10 bytes push `.text` over a 64-byte boundary, so
  all virtio drivers (Blk, Scsi, Gpu, Net, Rng, Fs) differ in size until this matches.

### G9 - SataControllerDxe IdeInitSetTiming (verified: module identical)
- Found as the one extra function in an otherwise all-exact module (CR check at line 1118, past the
  end of upstream's no-op `IdeInitSetTiming`). Decode: range-check Channel/Device; `Pci.Read` of
  VendorId/DeviceId into a `PCI_TYPE00`; for 8086:7111/8086:7010 read-modify-write config 0x40 and 0x42
  with bit 15 set. Matching details: a `PCI_TYPE00` (frame size), `Private->PciIo` re-read at each call,
  and `return EFI_ERROR (Status)` inside the loop (the image returns 1 there; a GCE bug). The comment
  line above the CR is ours (fills the line the image needs).

### G10, G11 - fw_cfg library and CC detection (shared by ~10 modules)
- Found as the common misses `QemuFwCfgInitialize`, `InternalQemuFwCfgDmaBytes`,
  `ConfidentialComputingGuestHas`, `MemEncryptTdxIsEnabled`, `LibPcdGet64` in every module linking
  `QemuFwCfgDxeLib` (QemuRamfbDxe, QemuKernelLoaderFsDxe, SmbiosDxe, SmbiosPlatformDxe, Ip4Dxe,
  UefiPxeBcDxe, PciHostBridgeDxe, QemuFwCfgAcpiPlatform, Tcg2Dxe, BdsDxe, VirtioNetDxe).
- G11: 28 lines added after the IOMMU check (block-scoped locals share one stack slot as in the image)
  plus `#include <Library/PcdLib.h>` on a new line (the IOMMU ASSERT moves 108 -> 109). The library INF
  does not list `PcdLib` (listing it changes BaseTools' link order away from the image's).
- G10: `MemEncryptTdxIsEnabled` exact. `ConfidentialComputingGuestHas`: decode `(msr & 7) ? (SNP ?
  0x102 : ES ? 0x101 : 0x100) : 0` exact; the image keeps the attribute in a register and stores it once,
  ours stores 0 first (78%). `mCurrentAttr`/`mCurrentAttrRead` are non-static in the image.
- G10 rev 2 (exact): the probe is inline in `ConfidentialComputingGuestHas` (store 0 if the CPUID leaf is
  missing or SEV unsupported; if any SEV_STATUS bit is set store SNP/ES/SEV by priority; otherwise no
  store), `volatile UINT64 mCurrentAttr` declared after a non-static `BOOLEAN mCurrentAttrRead`; the TDX
  cache globals non-static.
- G12: the remaining AutoGen.c offset. Collected for every module (first constructor ASSERT line, target
  minus ours): exactly the modules linking BaseMemEncryptSevLib are +18 or more, all others 0 apart from
  the TPM modules and modules with a different constructor count. +18 = two FixedAtBuild PCDs (9 AutoGen
  lines each); the PvUefi request-region pair, listed in the three SEV library INFs.
- Result: QemuRamfbDxe and QemuKernelLoaderFsDxe byte-identical; baseline 49 -> 47, PE-identical 67 -> 69.
- Earlier: QemuRamfbDxe 26412 -> 2153 differing bytes after G10/G11 rev 1. Remaining in all these modules: AutoGen.c line offsets
  (more FixedAtBuild PCDs listed by linked libraries in GCE's tree; +18 = two such PCDs, possibly the
  PvUefi pair) which shift every constructor ASSERT line in `ProcessLibraryConstructorList`.

### U2, U3 - observed backports
- U2 evidence: string `opt/org.tianocode/sp800155evt/%d` (only upstream from 6b256cef01).
- U3 evidence: string `Separator Event not Measured to RTMR[1]. Error!` (only from efaf8931bb).
- Apply when building the modules that contain them (PlatformPei / TdTcg2Dxe); check for conflicts.

### B4 - FDF video drivers
- Upstream 202302 `OvmfPkgX64.fdf` builds `QemuVideoDxe` only when CSM is off; the target has both
  `QemuVideoDxe` and `BiosVideoDxe` with CSM on.

## Toolchain findings

- **Clang is an LLVM trunk build from 2026, not a release.** The TDX image was uploaded to the bucket
  on 2026-08-31 (`timeCreated`); the GSetup date 2025-01-10 is a pinned label, not the build time.
  Per-function test on EnglishDxe (`tools/clang-sweep.sh`, functions identical out of 72):

  | Compiler | Exact | Notes |
  |---|---|---|
  | clang 13 / 14 / 15 / 16 | 46 / 50 / 53 / 57 | releases |
  | clang 17 / 18 | 60 / 60 | branchy `a \|\| b` everywhere |
  | 19-init-817, 19-init-2319 (2024-01/02) | 60 | before X86 jump-condition merging |
  | 19-init-6054 .. 19-init-14561, clang 19/20 | 59-61 | merging on, older cost model |
  | 20-init-17108 (2025-01-09) | 62 | |
  | 21-init-10306 (2025-04) / 22-init-6153 (2025-09) | 62 / 63 | |
  | **23-init-2308 .. 24-init-3796 (2026-01 .. 2026-08)** | **71 -> 72** | 71 with the first G1 draft; 72 after G1 rev 2 |

  Narrowed on the whole image (2026-12-22): `RtMemoryStatusCodeInitializeWorker`
  (StatusCodeHandlerRuntimeDxe) matches only with 23-init-9894 .. 24-init-211, not 24-init-3796. Full
  builds (baseline blob count / PE-identical / FFS-identical): 23-init-9894 84/32/38, 23-init-17745
  73/43/49, 23-init-19482 65/51/57, **24-init-211 and 24-init-455 49/67/73**, 24-init-3356 70/46/52,
  24-init-3796 (the previous pin) 73/43/48. Re-pinned to 24-init-211 (Chromium build of 2026-07-17);
  `llvm-objdump` in the image follows the same revision.

  The functions that separated releases (`StrnLenS`, `IoRead32`, `DivU64x32Remainder`, ...) differ by
  X86 branch-condition merging decisions; only 2026 trunk makes the same decisions as the target.
  EnglishDxe cannot tell 2026-01 from 2026-08 apart; larger modules may.
- Chromium snapshots: `https://commondatastorage.googleapis.com/chromium-browser-clang/Linux_x64/<name>.tar.xz`
  (list via the GCS JSON API on bucket `chromium-browser-clang`). They contain clang, lld and llvm-ar
  but not llvm-objdump (the Makefile uses the image's llvm-20 objdump for disassembly).
- Reconstruction technique (from G20): Google's module-local helpers are external, non-static
  `EFIAPI` functions. Writing them that way (rather than `static`) stops clang's IPSCCP from
  pruning branches and makes it emit functions in definition order, which matches the target's
  layout; `static` gives call-graph order (entry point first). Apply to all reconstructed modules.
- PE timestamp and checksum are zero in the target, so `SOURCE_DATE_EPOCH` does not reach the bytes.
- `__FILE__` is mostly the basename (`__FILE_NAME__` under clang); only `SafeString.c` embeds the full
  `/build/work/<hash>/...` path (from `SAFE_STRING_CONSTRAINT_CHECK`).

## Image assembly: verified not to be a blocker

Rebuilt the target's volumes from the target's own FFS files with our tools:
- LZMA: decompressing FVMAIN_COMPACT's GUIDed section and recompressing with our `LzmaCompress -e`
  gives the identical 1,484,595-byte stream.
- GenFv (`tools/fvreassemble.py`, using the `.inf` GenFds wrote for our build): SECFV, PEIFV (with XIP
  rebasing of the PEI modules), DXEFV (with `-F FALSE`, as GenFds passes for `FvForceRebase = FALSE`)
  and FVMAIN_COMPACT are byte-identical. (The FFS State byte must be fed un-inverted; GenFv inverts it
  for erase polarity 1.)
- FD: FVMAIN_COMPACT at 0, 0xFF fill, SECFV at 0x1CC000 = the target image, byte for byte.
So once every FFS file matches, the whole image matches: all remaining differences are module contents.

## Exact-hash baseline (`make baseline`)

`make baseline` produces an image with the **same SHA-256 as the target** (`d5023259...0effb`) out of
our build plus the target's own sections for every module that does not match yet. The list of those
modules is the progress metric and the regression gate: a change is good if the baseline stays
IDENTICAL and the list gets shorter.

How it works:
1. `make build` (from source, `GCE_BLOBS=TRUE`) -> `$(OUT)/OVMF.fd`.
2. `build ... fds` again via `tools/baseline-build.py`, which wraps BaseTools' `build` so that, right
   before GenFds (after `build` has regenerated depex and PCD DB files), `tools/baseline-override.py`
   runs: for every target FFS file that differs from `OVMF.fd` it writes the target's PE32, depex and
   (PcdPeim/PcdDxe) PCD database into that module's `OUTPUT/` directory, found from the debug path
   in the target's PE32. A VFR/UNI offset-table section, if present, goes to `<Name>.vfruni`, which
   the wrapper makes GenFds use in place of offsets taken from our `.map`. `--no-genfds-multi-thread`
   is needed: in makefile mode GenFds reuses the FFS files from the main build.
3. `tools/hashcheck.py` compares SHA-256 and lists any differing FFS files.
Outputs: `$(OUT)/OVMF-baseline.fd` and `$(OUT)/baseline-blobs.txt` (one line per overridden module:
name, FFS GUID, build dir, which sections were taken). The overrides stay in `edk2/Build/`, so do not
follow a baseline with a `CLEAN=0` build; the default `make build` starts clean. The override runs
inside the container and reads `/repro/images/...`, so `images/` must be a real directory in the
checkout, not a symlink out of the bind mount (matters for worktrees).

Status (2026-12-23): **IDENTICAL; 30 modules from the target's sections** (86 at first; 87 when G20
replaced GSetup's binary INF with source; 75 after B7; 74 after U12; 73 after G9; 49 after re-pinning the compiler to 24-init-211; 47 after G10-G12; 43 after U13, G13-G15; 42 after U15/G18; 40 after U16/U17; 36 once XIP PEIMs that match after relocation were no longer overridden: PcdPeim, ReportStatusCodeRouterPei, StatusCodeHandlerPei, S3Resume2Pei were already reproduced, and only differed in the from-source FV because GenFv places them after modules of other sizes; 35 after G17; 34 after U18/G26; 35 when G23 replaced PvUefiRuntimeDxe's binary INF with source; 34 after G28; 33 after G29; 32 after G5; 33 when G22 replaced PvUefiPei's binary INF with source; 34 when G6 did the same for TrEEAcpi; 33 after G27 rev 3, QemuVideoDxe; 32 after G6 rev 4, TrEEAcpi; 31 after G36 rev 3, PciHostBridgeDxe; 30 after G72, BootScriptExecutorDxe). CpuDxe and CpuMpPei appear twice each; the FVMAIN_COMPACT
FV_IMAGE file and the XIP-rebased PvUefiPei follow from the rest. The F4 stand-ins (PvUefiPei,
PvUefiRuntimeDxe, TrEEAcpi, Csm16) are blobs too but are not counted, because they are wired in as
binary INFs and match by construction; they are the other half of the remaining work.
Getting here needed no edk2 change beyond the ledger, only the iasl version (B5): the last difference
was RamDiskDxe's SSDT Creator Revision.

## Delta log (module by module)

Every difference from upstream edk2 found while making a module byte-identical, in the order found.
*Origin* says whether it is an upstream commit Google carries (a backport) or Google's own change;
*Security* uses the ledger scale. A module is listed once it is identical (or the delta is confirmed).

| Module | Delta | Origin | Security | Entry |
|---|---|---|---|---|
| (all) | Compiler: clang trunk 2026-07-17 (24-init-211), NASM 3.01, iasl 20250807, no LTO | toolchain | none | B1, B5 |
| (all with HII resources) | CLANGDWARF HII resource sections (logo etc.) | upstream 2023-05 | none | U12 |
| SataController | `IdeInitSetTiming` programs PIIX IDE timing (upstream no-op); returns `EFI_ERROR(Status)` (=1) on config errors, a bug | GCE | none | G9 |
| QemuRamfbDxe, QemuKernelLoaderFsDxe (+ all fw_cfg users) | fw_cfg constructor reads `etc/csm-boot`, `etc/disable-csm`, `goog/early-pci` into PCDs | GCE | review | G11, B7 |
| (all SEV-lib users) | SEV attribute probed from CPUID/SEV_STATUS MSR, not the PCD; TDX check = cached `TdIsEnabled()` | GCE | review | G10 |
| (all SEV-lib users) | BaseMemEncryptSevLib INFs list the PvUefi request-region PCDs (unused; +18 AutoGen lines) | GCE | none | G12 |
| TcpDxe | `TcpIcmpInput` locals initialized | upstream 2022-11 | none | U13 |
| VirtioScsiDxe | accepts devices reporting MaxChannel 1 (driver still uses channel 0 only) | GCE | none | G13 |
| PciHotPlugInitDxe | IO-window changes; reservation hints also from Google (0x1AE0) bridges | upstream 2023 + GCE | review | U14, G14 |
| SmbiosPlatformDxe | SMBIOS tables from GCE fw_cfg file `etc/smbios/smbios-tables-uefi`; upstream's validation gate removed; flags to SmbiosDxe | GCE | review | G15 |
| SmbiosDxe | CodeQL overflow fixes; table publication deferred to the last record, duplicate-handle check only after installation (GCE flags) | upstream 2022-11 + GCE | none | U15, G18 |
| Ip4Dxe | Reset-to-default frees the address arrays | upstream 2023-12 | none | U16 |
| UefiPxeBcDxe | PixieFail fixes CVE-2023-45234/45235 present; CVE-2023-45237 (and TcpDxe's CVE-2023-45236) absent | upstream 2024-01; later fixes missing | review | U17, U-v |
| NvmExpressDxe | `Supported` skips Google NVMe disks (vendor 0x1AE0) that a vendor-specific PCI capability marks non-boot (DEBUG_VERBOSE " == Skipping NVMe disk that is not a boot disk"); 96 added lines, helper `NvmeIsNonBootDisk` external and SysV (a static helper is inlined) | GCE | review | G17 |
| PciSioSerialDxe | DEBUG_VERBOSE serial-parameter logs (upstream f35d3a5bd3); SerialWrite timeout x10; 3 code-free lines before line 550 | upstream 2025-01 + GCE | none | U18, G26 |
| PciBusDxe | early enable of every PCI device incl. bus master when the host sets `goog/early-pci`; host-programmed bridge bus numbers kept (PciScanBus, ResetAllPpbBusNumber) | GCE | review | G28 |
| DxeIpl | PvUefi request area mapped shared in the DXE page tables (TDX shared bit / no SEV C-bit) | GCE | critical | G29 |
| VirtioNetDxe | host fw_cfg `etc/networking` decides whether the virtio-net driver loads | GCE | review | G5 |
| PciHostBridgeDxe | host whitelist confines 32-bit MMIO allocation; small 64-bit BARs placed below 4GB; I/O port 0 never allocated; root-bus scan skips bridged buses | GCE | review | G36 |
| LegacyBiosDxe | CSM refuses SEV/TDX guests; IVT read via a global (avoids clang dropping Int86) | GCE | review | G37 |
| BootScriptExecutorDxe | CcExitLib #VC hardening (U29); SVSM parts parked | upstream | review | U29 |
| CpuMpPei, CpuDxe | APIC IDs from the hypervisor (U30-U32) gated on PvUefi bit 21 (G52); x2APIC from fw_cfg (G51); MTRR sync log (G53); SVSM parts parked | upstream + GCE | review | U29-U32, G50-G53 |
| SecMain | SEC accepts only host-flagged TD memory up to 2 TiB | GCE | critical | G54 |
| TdTcg2Dxe | SP800-155 Event3 recognition (U23); boot separator measured into a different RTMR (G31); TcgCommLogEvent, an InstallAcpiTable line shift, DriverEntry inlining and the library set open | upstream + GCE | review | U23, G31 |
| Tcg2ConfigPei, Tcg2PlatformPei | no module source change; link AmdSvsmLib (parked SVSM) and the timer/PCI library edge (AutoGen +109) | GCE library set | none | observed |
| TpmMmioSevDecryptPei | module functions exact; differences are the parked SEV-SNP page-state code in MemEncryptSevLib (SEV-only) | upstream SEV series | none (TDX focus) | observed |
| UiApp | no GCE change in its own sources; all differences come from UefiBootManagerLib (G24), PvUefiLib (G21) and UefiHiiLib template data | via libraries | none | observed (lane2) |
| Tcg2Dxe | measured-boot gate keyed on the host-supplied firmware version (G46), firmware-info struct (G45), SP800-155 Event3 (U23) | GCE + upstream | critical | G45, G46, U23 |
| PlatformDxe | PvUefiSetMode (2) at the start of PlatformInit | GCE | review | G32 |
| BdsDxe (UefiBootManagerLib, PlatformBootManagerLib, X86QemuLoadImageLib) | CSM gating, host notifications via PvUefi and port 0x504, fallback-shim emulation (new library), Shell option and NvVars restore removed, `etc/uefi-ignore-injected-kernel` | GCE | critical | G24, G38, G39 |
| QemuVideoDxe | two Google display devices (0x1ae0:0xa001/0xa002) as Bochs variants; Bochs modes 24-bit | GCE | none | G27 |

SEV-SNP / SVSM code under TDX (audit, lane3; full notes in `notes/svsm-tdx-reachability.md`):
- The upstream SVSM series and SEV-SNP code are in the image (AmdSvsmLib in SecMain, CpuMpPei, CpuDxe,
  BootScriptExecutorDxe; SVSM calling-area handling in CcExitLib's #VC handler; RMPADJUST in MpInitLib;
  SNP page-state/PVALIDATE in MemEncryptSevLib, also in AmdSevDxe, IoMmuDxe, FvbServicesRuntimeDxe).
  Not reproduced (user decision: TDX is the trust focus); the baseline carries Google's bytes.
- Verdict: no SEV/SNP/SVSM code is active on a correctly configured TD; every path is reachable but inert.
  Paths are gated either by MemEncryptSev*IsEnabled () (FALSE on a TD) or by the #VC vector (0x1D), which a
  TD never receives (TDX delivers #VE, 0x14). Evidence by address for SecMain, AmdSevDxe,
  TpmMmioSevDecryptPei and MemEncryptSevLib, and (from disassembly) for CcExitLib, MpInitLib/CpuMpPei/CpuDxe,
  IoMmuDxe, FvbServicesRuntimeDxe and BootScriptExecutorDxe.
- The single gate is CPUID 0x8000001F (SEV bit 1 / SNP bit 3), checked after CPUID 0x80000000. In this
  image's SecMain #VE handler CPUID is answered from a table (leaf 0x8000001F special-cased), which lane3
  reads as part of the TD's measured launch configuration, not a live host call. RDMSR/WRMSR do go to the
  host (TDVMCALL), so SEV_STATUS (MSR 0xC0010131) is host-controlled, but it is only read behind the CPUID
  gate.
- Reset vector / earliest SEC (`notes/reset-vector-tdx-review.md`): on the TD entry path the only operations
  before the guest type is set to TDX are a GDT load and four CPUIDs in IsTdx (leaves 0, 1, 0, 0x21); no
  RDMSR/WRMSR, GHCB, TDCALL/VMCALL or port I/O. The reset vector is upstream's.
- The real OvmfPkg AmdSvsmLib (not AmdSvsmLibNull) is linked into SecMain, the larger copies of CpuMpPei
  (EDADEB9D) and CpuDxe (1A1E4886), and AmdSevDxe. AmdSvsmSnpVmsaRmpAdjust (CpuMpPei @0x3a24) has both
  arms: the SVSM calling protocol (VMGEXIT to the calling area) when an SVSM is present, else the RMPADJUST
  instruction; CcExitLib carries the SVSM calling-area #VC handling. All inert on a TD (SevSnpIsEnabled is
  FALSE). The smaller CpuMpPei/CpuDxe copies have no AmdSvsmLib. Open: why the image carries two copies of
  each and which one a TDX boot dispatches.

Open (found, not yet reproduced):
- TdxDxe (G16): characterized, not byte-reproduced (lane3). Every TdxDxe.c ASSERT after line 112 is
  275 lines later in the image; the added code is a static block that -Oz inlines whole into
  TdxDxeEntryPoint (2997 bytes in the image vs 1433 upstream), so matching it is a register-allocation
  problem with low odds. What it does is in the G16 row: a TD quote fetched through the host at boot,
  reduced-#VE and topology enumeration switched on from TD features0, an x2APIC-ID check. Upstream's
  MapGPA-retry change (`212cf07aaa`, `8a41004643`) is NOT in the image; Google's own retry is in
  BaseMemEncryptTdxLib (G30). Security: critical.
- PeiCore (G25, observed): Image.c has 3 more lines before line 284 and 25 more between 516 and 825
  (no upstream revision matches, tools/fileversion.py); the functions there differ only by those
  `__LINE__` shifts, so the added lines carry no code of their own visible in the image. The target
  also links BaseAcpiTimerLib (+ BasePciCf8Lib, constructor `AcpiTimerLibConstructor`), puts
  BaseIoLibIntrinsicSev and BaseCacheMaintenanceLib early in the link order, and its AutoGen.c is 152
  lines longer. A TimerLib edge in PeiMain.inf gives the constructor but only 6 of the 152 lines and not
  the order, so (as for G24) a GCE library with no surviving code of its own is in PeiCore's graph.
  Security: none known (no new strings or code paths).
- UefiBootManagerLib (G24, in progress; blocks ConPlatformDxe, DriverHealthManagerDxe, Shell, UiApp,
  BdsDxe): GCE's UefiBootManagerLib links PvUefiLib. Evidence, all from modules whose own code already
  matches (ConPlatformDxe 162/163, DriverHealthManagerDxe 179/180, Shell 1671/1673 functions; only the
  constructor list differs):
  - the target has two more constructors, DxePciLibI440FxQ35's and AcpiTimerLibConstructor; every
    UefiBootManagerLib user gains them, and so do the PvUefiLib consumers;
  - the target's link order puts BaseIoLibIntrinsicSev and UefiMemoryAllocationLib early, the pattern of
    identical modules that link DxeMemEncryptSevLib (Ip4Dxe, SmbiosDxe, QemuRamfbDxe). A direct TimerLib
    edge in UefiBootManagerLib cannot produce it (tools/libsearch.py, beam 15, depth 4); UefiBootManagerLib
    -> PvUefiLib -> MemEncryptSevLib (+ TimerLib) does (tools/liborder.py --add-inf);
  - that needs DxeMemEncryptSevLib and CcExitLib to accept UEFI_APPLICATION (UiApp, Shell), so GCE's
    INFs must allow it;
  - AutoGen.c: the constructor list sits 117 lines later in all three modules; the PvUefiLib +
    MemEncryptSevLib graph accounts for 76, leaving 41 (12 are PcdCsmBoot/PcdCsmEnable, the dynamic PCDs
    tokens 41/42 that the target BdsDxe reads and ours does not, for "CSM boot is disabled" in BmBoot.c).
  GCE code in the library (from the target BdsDxe's strings): fallback-shim emulation (scans every file
  system for a `boot.csv` and adds a boot option from it, "Attemping to emulate the fallback shim"), CSM
  boot gating, `etc/uefi-ignore-injected-kernel`. Done (a6f7c426cb, after G21): PvUefiLib, PcdCsmBoot and PcdCsmEnable listed; TimerLib needs no
  edge of its own (MemEncryptSevLib -> CcExitLib -> LocalApicLib brings it). Left: the IoLib/TdxLib
  order and 28 AutoGen.c lines, both consistent with the separate feature/telemetry library PvUefiLib
  links in GCE's build (lane2's PvUefiConfig.c stand-in); its INF is not pinned yet. Security: review (boot policy; the fallback emulation picks a boot loader from disk contents).
- QemuFwCfgAcpiPlatform (G19): the host-driven ACPI table loader is extended with GCE commands
  (`ProcessCmdAddPciRootStage1/2`, `ProcessCmdAddPciHoles`, `ProcessCmdDumpBytes`), a "Compare Only" mode
  (`ASSERT (!EFI_ERROR (Status) || CompareOnly)`), a PCI resource whitelist read from fw_cfg
  `etc/pci-crs-whitelist`, and DSDT generation per PCI bus ("Writing DSDT for bus %x ..."). Large;
  `InstallQemuFwCfgTables` is 0.44 similar. Security: critical (host-supplied commands shape the guest's
  ACPI tables, which the OS trusts).
- VirtioNetDxe, PlatformDxe: extra constructors attributable only to the modules themselves (G5 and a
  GCE PlatformDxe).

Problems encountered (method notes):
- An upstream commit can be present even when the first ASSERTs do not move (U15 changes lines only
  below them): check every ASSERT site, not the first.
- Line numbers are bytes: every ASSERT carries `__LINE__`, so a reconstruction must also match line
  counts; comments marked "ours" fill lines whose content the image cannot show.
- `static` vs not, `volatile`, declaration order and if/else shape all change codegen; the image is
  the arbiter (see `tools/reconstruct-module.md`).
- AutoGen.c line counts depend on which PCDs every linked library's INF lists, even unused ones; an
  INF edit can change bytes in modules that never call the library (G12). Adding a library class to an
  INF can change link order (G11's `PcdLib`).
- OVMF builds its own copies of some drivers (`OvmfPkg/SataControllerDxe`, not MdeModulePkg's).

## Library set (in progress)

Across all modules the most frequent non-exact function is `ProcessLibraryConstructorList` (32
modules), i.e. a different library set or order. In ConPlatformDxe the target links
`BaseIoLibIntrinsicSev` first, `UefiMemoryAllocationLib` right after `BaseMemoryLibRepStr`, and
`DxeHobLib` before `UefiHiiServicesLib`; ours differs (`tools/funcorder.py --libs`). Single-edge
hypotheses (`tools/liborder.py`) reach 15/16 of the target order, the best all adding a consumer of
`DxeServicesLib`; the library INFs involved match upstream. Single dependency removals and pairs of
constructor flips do not improve on 13/17 either: the target order is not reachable from ours by small
changes under BaseTools' algorithm (`liborder.py` reproduces ours exactly). Open: possibly how GCE's
build drives the link (archive extraction order), or a larger library-set change. Parked. Next most frequent misses:
`ConfidentialComputingGuestHas`, `MemEncryptTdxIsEnabled`, `MemEncryptSev*`, SNP page-state and
`CcExitLib` handlers (the U11 SVSM series), and `QemuFwCfgInitialize`/`InternalQemuFwCfgDmaBytes`
(GCE `QemuFwCfgDxeLib`, see B7).

## Module status

Full-platform build (`make build`, toolchain and switches as pinned; `GCE_BLOBS=TRUE`, `GCE_CRYPTO=TRUE`):
- Crypto: every BoringSSL/BaseCryptLib function in SecMain, Tcg2Pei, Tcg2Dxe, TdTcg2Dxe identical (B11).
  Per-function, the crypto modules are at SecMain 255/277, Tcg2Pei 279/307, Tcg2Dxe 342/374,
  TdTcg2Dxe 181/194; the rest is TPM/TDX-side (PvUefi patches, PCD tokens, library set).
- PE level (`make compare`): **29 byte-identical** of 111 built modules: AcpiTableDxe,
  BootGraphicsResourceTableDxe, CapsuleRuntimeDxe, CpuIo2Dxe, Dhcp4Dxe, DiskIoDxe, DpcDxe, EbcDxe,
  EhciDxe, EnglishDxe, Legacy8259, MnpDxe, MonotonicCounterRuntimeDxe, NullMemoryTestDxe, ScsiBus,
  ScsiDisk, SetupBrowser, SioBusDxe, SnpDxe, TerminalDxe, Timer, Udp4Dxe, UsbBusDxe, UsbKbDxe,
  UsbMassStorageDxe, VirtioPciDeviceDxe, VlanConfigDxe, WatchdogTimer, XhciDxe. 12 more within 7 bytes
  (AtaAtapiPassThruDxe, BiosVideoDxe, EmuVariableFvbRuntimeDxe, FaultTolerantWriteDxe,
  GraphicsConsoleDxe, IncompatiblePciDeviceSupportDxe, Metronome, PcRtc, PcdDxe, Ps2KeyboardDxe,
  ResetSystemRuntimeDxe, S3SaveStateDxe), likely all B7 (confirmed for Metronome).
- FFS level (`tools/ffscompare.py`, modules as placed in the FVs): **35 of 124 files identical**
  (the PE-identical DXE modules except where the FV copy differs, both APRIORI files, and the
  stand-ins PvUefiRuntimeDxe, GSetup, TrEEAcpi, Csm16). PEI/SEC modules are compared rebased, so they
  also need the layout before them to be identical.
- Layout (`tools/fdlayout.py`): every FV has the same files in the same order with the same types,
  attributes and section structure. Remaining: `VirtioNetDxe` depex (G5).
- ResetVector: byte-identical (U9, U10). FFS identical: 36 of 124.
- Most frequent per-function misses: `ProcessLibraryConstructorList` (DSC library set),
  `ConfidentialComputingGuestHas`, `MemEncryptTdxIsEnabled`, `QemuFwCfgInitialize`/`InternalQemuFwCfgDmaBytes`.

## Tools

- `make compare`: per-module byte comparison against the target `.fd`.
- `make asmdiff MOD=X`: normalized disassembly diff (addresses stripped), `out/clangN/diff/X.diff`.
- `tools/assertlines.py`: ASSERT (file, line, expression) per call site, target vs built. A
  constant line shift localises a source insertion; this is how G0, G1 and G3 were found.
- `tools/funcmatch.py` (`make fnmatch MOD=X`): per-function exact/similarity match using the built
  linker map; separates compiler differences (unpatched functions) from source differences.
- `tools/clang-sweep.sh MOD INF compiler...`: build one module with each compiler (distro major or
  Chromium snapshot) and report per-function matches.
- `make libobj LIB=... OBJ=... FUNC=...`: recompile one library after a full build and disassemble one
  function (sub-second iteration on a source variant).
- `tools/module-matrix.sh SNAP`: build every module of the target individually and compare.
- `tools/fdlayout.py`: FV / FFS / section tree of an image (diff target vs built to reconstruct the FDF).
- `tools/ffscompare.py`: whole-image metric, every FFS file's bytes matched by FV and GUID.
- `tools/pcddb.py`: decode the PEI/DXE dynamic-PCD databases (named from a build's AutoGen.h).
- `tools/pcdslots.py`: align target and built PCD databases; candidate names for each extra token.
- `tools/pcdusers.py`: which target modules read/write which dynamic PCD token (from disassembly).
- `tools/extract-blobs.py` (`make blobs`): extract the no-source GCE modules and Csm16 from the image.
- `make fetch-target` / `make fetch-clang`: Google's image from its bucket and the pinned clang snapshot,
  checksum-verified (run automatically by `make build`).
- `make image-ci`: build environment without the compiler-sweep toolchains (CI).
- `tools/funcorder.py`: library link order of the target vs ours (each built function located in the
  target by exact match; `--libs` prints the two library sequences side by side).
- `tools/liborder.py`: BaseTools' library ordering (`GetModuleLibInstances`) re-run offline from a
  module's build dir, reproducing our order exactly (including BaseTools' remove-while-iterating
  quirk); `--edge Lib:Class`, `--ctor/--noctor Lib` test library-set hypotheses without a build.
- `tools/fileversion.py`: which upstream revision of a source file the target was built from, by
  its ASSERT (line, expression) sites; exact-line score plus a shift-tolerant score for patched files.
  (`tools/assertlines.py` now handles XIP PEI/SEC images, whose listings carry ImageBase.)
- `tools/builderr.sh <log>`: the compiler/linker error behind a quiet `build -q` failure.
- `make baseline`: exact-hash baseline (see above), via `tools/baseline-build.py`,
  `tools/baseline-override.py` and `tools/hashcheck.py`.
