# TDX measurement map: what a verifier of a GCP TDX guest can and cannot trust

Defensive analysis, no source changes. Threat model is TDX's: the host (hypervisor + VMM)
is untrusted; the TD launch measurement (MRTD), the runtime measurement registers (RTMR0-2) with
the CC event log (CCEL), and the vTPM where used, are the only things a verifier relies on.

Method: every claim is grounded in the reproduced source (`research/goog-edk2/edk2`, branch
`goog-repro`) with `file:line`, or in a `PATCHES.md` / `SECURITY.md` ledger entry, or marked
**[inferred]** where it rests on TDX architecture rather than a traced line. Same discipline as the
byte work (real function bounds, pairing). Addresses are image offsets where cited from disasm.

--------------------------------------------------------------------------------------------------
## 1. The measurement registers, and where firmware events actually land

### 1.1 MRTD (TD launch measurement) = BFV only
TDVF metadata (`OvmfPkg/ResetVector/X64/IntelTdxMetadata.asm:60-112`) lists five region types; only
one carries `TDX_METADATA_ATTRIBUTES_EXTENDMR (0x1)`:

| Region | Section type | EXTENDMR? | In MRTD? |
|---|---|---|---|
| BFV (boot firmware volume = code) | 0 | yes (`:72`) | **yes** |
| CFV (config FV = Secure Boot default vars) | 1 | no (`:80`) | no |
| TDX heap/stack (temp mem) | 3 | no (`:88`) | no |
| TDX init mem (temp mem) | 3 | no (`:96`) | no |
| TD HOB | 2 | no (`:104`) | no |
| OVMF page table (temp mem) | 3 | no (`:112`) | no |

So MRTD is the firmware **code** volume, finalized by the TDX module at TD build before any
firmware instruction runs. It is static: a verifier that knows the firmware image knows MRTD, and
the host cannot change MRTD without changing the image. Everything else listed (the Secure Boot
default-key volume, the TD HOB the VMM supplies, temp memory) is loaded **but not in MRTD**. This is
upstream OVMF TDVF layout, not a GCE change, but it is the backstop for everything below.

### 1.2 RTMR mapping and the PCR0 trap
`TdTcg2Dxe` maps TPM PCR indices to CC measurement registers (`TdTcg2Dxe.c:954-977`,
`MapPcrToMrIndex`):

| PCR | MrIndex | Register |
|---|---|---|
| 0 | 0 | MRTD |
| 1, 7 | 1 | RTMR0 |
| 2-6 | 2 | RTMR1 |
| 8-15 | 3 | RTMR2 |

**PCR0 maps to MRTD, which cannot be extended at runtime.** `TdHashLogExtendEvent` explicitly
rejects it: `if (MrIndex == CC_MR_INDEX_0_MRTD) { "MRTD cannot be extended in TDVF"; return
EFI_INVALID_PARAMETER; }` (`TdTcg2Dxe.c:1358-1361`; the PE/COFF path at `:1380` and the generic path
both do `MrIndex - 1` for RTMR0-2). Consequence: **any firmware event mapped to PCR0 has no RTMR
home at all** on the TDX attestation path. See finding F1.

### 1.3 The vTPM leg (optional, build-gated, host-gatable)
On a TD, `DxeTpmMeasurementLib::TpmMeasureAndLogData` measures into the RTMR via
`CcMeasureAndLogData` (result ignored) **and then** into the vTPM via `Tpm20MeasureAndLogData`,
returning the TPM status (G60; `d6d303de78`). The vTPM leg is gated by a FixedAtBuild BOOLEAN PCD
(`PcdCcMeasureAlsoToTpm`, TRUE in GCE's build; G60 rev 2). The vTPM leg goes through `Tcg2Dxe`
(DXE) / `Tcg2Pei` (PEI) and therefore through the **host-controlled G46 gate** (see 2.B). The RTMR
leg does not pass the G46 gate.

Net: there are two parallel measured-boot records on a GCE TD with vTPM:
- RTMR0-2 + CCEL: not host-gatable per event, but PCR0 events are dropped (1.2).
- vTPM PCR0-7: carries PCR0 events, but the host's `FirmwareVersion` variable decides which
  measurements happen at all (G46), from the first PEI measurement on.

### 1.4 CCEL
The CC event log is the verifier's replay of RTMR0-2. GCE's log differs from upstream OVMF TDVF in
the ready-to-boot separator placement (G31, see 3.2). CPU-location handoff is measured only when
`PcdTpmPlatformClass == SERVER` (`TdTcg2Dxe.c:1650`), which is CLIENT here, so that event is absent;
`MeasureHandoffTables` does **not** measure ACPI/SMBIOS content (`:1637-1679`).

--------------------------------------------------------------------------------------------------
## 2. Host-controlled input inventory

"Measured?" = whether the value (not merely a derived table) is extended into a measurement before
the firmware acts on it. **"after use" / "patched after" is the dangerous class**: a value measured
after it is consumed, or data patched into a blob after that blob was measured.

### 2.A fw_cfg files

| fw_cfg item | Consumed in | Influences | Measured? |
|---|---|---|---|
| `etc/table-loader` + ACPI blobs | `AcpiPlatformDxe/QemuFwCfgAcpi.c` | ACPI tables incl. PCI `_CRS` windows, DSDT | **blob measured RTMR0 at download (`:576`, PCR 1, EV_PLATFORM_CONFIG_FLAGS), THEN patched** by GCE AddPciRoot/AddPciHoles/whitelist (G19). Installed tables never re-measured. |
| `etc/pci-crs-whitelist` | `QemuFwCfgAcpi.c` (G19), `PciHostBridgeDxe` (G36) | PCI MMIO `_CRS` windows + 32-bit MMIO allocation | **never measured** (G19). Clamped to firmware windows (G19 rev 3), which are themselves host-derived (2.C). |
| `etc/mmcfg_mem_reservation` | `PlatformInitLib` PlatformMemMapInitialization (G48) | moves 32-bit PCI aperture base +256 MiB; reserves the gap; aperture ends 0xFEBFF000 | **never measured** (G48); on TDX the resulting map is not in MRTD. |
| `opt/ovmf/X-PciMmio64Mb` | `AcpiPlatformDxe`, `PciHotPlugInitDxe` | size of the 64-bit PCI MMIO aperture | **not measured** [verified consumers; unmeasured inferred from no measure call on the path]. See F3. |
| `etc/e820`, `etc/reserved-memory-end`, `etc/extra-pci-roots` | `PlatformPei` / `PlatformInitLib` | guest memory map, PCI root count | **not measured** [inferred]. |
| `etc/smbios/smbios-anchor`, `etc/smbios/smbios-tables*` | `SmbiosPlatformDxe/Qemu.c` | SMBIOS tables (OS-visible config table) | **not measured** (no TpmMeasure call in that module). See F3. |
| `etc/csm-boot` -> PcdCsmBoot | BDS: `UefiBootManagerLib` (G24), `BdsEntry` (G24 rev 6) | skips UEFI boot options; skips UEFI recovery/default fallback after failed boot | **not measured**. |
| `etc/disable-csm` -> PcdCsmEnable | `UefiBootManagerLib` (G24) | a legacy boot option halts the machine | **not measured**. |
| `etc/uefi-ignore-injected-kernel` | `X86QemuLoadImageLib` (G39) | disables the legacy bzImage fallback used when LoadImage of the fw_cfg kernel is Secure-Boot-rejected | **not measured**. |
| `goog/early-pci` | `PciBusDxe` (G28) | turns on bus-mastering + IO/mem decode for every PCI device during enumeration (early DMA) | **not measured**. |
| `etc/networking` | virtio-net load decision (G5) | whether the NIC driver loads | **not measured**. |
| `opt/org.tianocore/sp800155evt/%d` | `PlatformPei` (U28) | SP800-155 platform-ID events | content host-supplied; **logged** to the TPM event log as EV_NO_ACTION (not an RTMR/PCR extend). |
| `opt/org.tianocore/IPv4/IPv6[PXE]Support` | network stack | network-boot enablement | not measured. |
| `etc/tpm/config` | TPM config | vTPM/Tcg configuration | not measured [inferred]. |
| `etc/boot-menu-wait`, `etc/system-states`, `etc/smi/*`, `etc/msr_feature_control`, `etc/hardware-info`, `etc/fdt`, `etc/ramfb`, `etc/edk2/https/*` | various | boot timeout, S-states, SMM (n/a on CC), MSR, platform info, console, TLS trust | not measured [inferred]; `etc/edk2/https/cacerts` is a host-supplied TLS trust store for HTTPS boot. |

### 2.B PvUefi host variables and replies (the host is in the trust path directly)

| Input | Consumed in | Influences | Measured? |
|---|---|---|---|
| `FirmwareVersion` host variable | `PvUefiLib` -> `Tcg2Pei` MeasureCRTMVersion (G44), G46 gate (G46) | (1) the "GCE Virtual Firmware v%u" string extended into **PCR0** as EV_S_CRTM_VERSION; (2) its mere **presence** decides which TPM measurements run at all (G46) | the string is measured into **vTPM PCR0** only (PCR0 has no RTMR, 1.2), and that leg is itself gated by the same variable. Host picks both the value and the gate. |
| PvUefi feature bits (negotiated) | `PvUefiLib`; e.g. fallback-shim bit -> `FallbackEmulationLib` (G38) | enables host-driven boot-loader selection from disk contents | negotiation not measured. |
| Secure Boot verdicts | `BaseCryptLib` PKCS#7/X.509/Authenticode -> host over port 0xAD80 (B13) | **every Secure Boot pass/fail verdict** (host decides); guest clock sent for Authenticode | not a measurement; host-decided trust verdict. |
| UEFI variables (authenticated vars incl. PK/KEK/db/dbx) | served by host (B13) | Secure Boot key material and all NV vars | host-served; CFV defaults also outside MRTD (1.1). |
| Any PvUefi request/reply | host-shared buffer at 0x1600000 in PEI/boot (G40), XMM transport at runtime (G33) | all of the above | buffer region host-shared (no C-bit / TDX shared); not measured. |
| Loaded-module reports | `DxeCore` -> host (G42/G43) | host learns each image name + load address as it loads | informational to host; not measured. |

### 2.C TD HOB, resource attributes, PlatformInfoHob (consumed before any RTMR exists)

| Input | Consumed in | Influences | Measured? |
|---|---|---|---|
| TD HOB resource-attribute bit 28 (per range) | `SecMain`/`SecTdxHelper` TdxHelperProcessTdHob (G54) | which UNACCEPTED ranges SEC accepts eagerly, up to 2 TiB | **never measured**: TD_HOB not in MRTD (1.1), and SEC runs before any RTMR extend. Host decides per-range acceptance. |
| TD HOB memory map / resource descriptors | SEC/PEI | guest physical memory map | not measured. `ValidateHobList` even admits bit 28 into the valid ResourceType table (G54, reproduced literally). |
| PlatformInfoHob-derived values (host memory map, host-bridge/PCI window bases) | `PlatformPei`/`PlatformInitLib`; feed PcdPci*Base/Size used by G19 GetPciInfo | the PCI root-bridge windows that clamp the `etc/pci-crs-whitelist` entries (G19 rev 3) | **not measured**; this is why the G19 clamp "cannot widen beyond firmware windows" does not help a verifier: the windows are host-derived and outside MRTD. |

### 2.D CPUID / MSR

- **TDX detection is trustworthy**: TdProbe / cached `TdIsEnabled()` (G0, G10) rests on the TDX
  module's own signal (CPUID leaf 0x21 "IntelTDX" / the TDX work area), which the module
  virtualizes, not the VMM.
- **SEV probe is host-reachable but inert**: the SEV attribute is read from CPUID `0x8000001F` and
  the `SEV_STATUS` MSR `0xC0010131` (G0/G10). On a TD these are AMD leaves the TDX module does not
  own, so their values are serviced by the VMM through #VE **[inferred from TDX arch]**. All SEV
  code is gated on CPUID 0x8000001F / #VC and is unreachable on a correctly configured TD
  (SECURITY.md SEV-SNP/SVSM audit, `notes/svsm-tdx-reachability.md`). Verifier action: confirm the
  measured TD config has CPUID 0x8000001F SEV/SNP bits clear.
- **General rule [inferred]**: CPUID leaves / MSRs the TDX module virtualizes return TD-controlled
  values; everything else is injected by the VMM via #VE and is host-controlled. The firmware's
  feature detection that uses VMM-serviced leaves is therefore reading host input. None of these
  reads are measured.
- `etc/msr_feature_control` is a host fw_cfg item that drives an MSR write (2.A).

### 2.E I/O port 0x504 (host-notify channel)
- Host replies steer and stall boot: before StartImage the firmware writes 5 and spins until the
  host answers, then 8 (legacy 9/1, refused 9/2) (G24); on the unable-to-boot path it writes 6,2,2
  (G24 rev 5). The host can withhold the reply to stall boot.
- ASSERT reports go to 0x504 and an assertion can **reset the guest** (G1).
- None of this is measured. The byte at the port is host-controlled in both directions.

--------------------------------------------------------------------------------------------------
## 3. Verifier guidance

### 3.1 What to rely on, in order
1. **MRTD** for firmware-code identity (the BFV). This is the only thing that pins the firmware
   image; it is where "is this the firmware I think it is" must be checked. CFV (Secure Boot
   defaults), TD HOB, and temp memory are **not** covered (1.1).
2. **RTMR0-2 via CCEL** for runtime pre-boot events. Replay the CCEL and recompute RTMR0-2. Expect
   the GCE layout deltas in 3.2.
3. **vTPM quote** (if used) for PCR0-7 incl. firmware identity events, but **only if** you can also
   establish that the G46 gate was open (see 3.3) - otherwise PCR0/POST events may be silently
   absent while the quote still verifies.

### 3.2 GCE layout deltas vs upstream OVMF TDVF (a verifier built for upstream will mismatch)
- **Ready-to-boot separator is in RTMR1, not RTMR0** (G31; `TdTcg2Dxe.c:2164`,
  `MeasureSeparatorEvent(2)` = MrIndex 2 = RTMR1; the earlier PCR7 separator at `:2108` is RTMR0).
  Upstream puts the ready-to-boot separator at MrIndex 1 (RTMR0). The code comment at `:2162` even
  notes "PCR[7] (is RTMR[0]) is already done".
- **A "GCE NonHostInfo" event (EV_NONHOST_INFO 0x11) in PCR0** naming the CC type (TDX=3, SEV
  variants, none) between CRTM version and main BIOS (G35). PCR0 -> vTPM only (1.2).
- **CRTM version in PCR0 is the host's string** ("GCE Virtual Firmware v%u" from the host
  `FirmwareVersion` variable), not `PcdFirmwareVersionString` (G44).
- **ACPI blobs measured into RTMR0 then patched** with host PCI windows; the whitelist is never
  measured (G19). A verifier replaying RTMR0 sees the pre-patch blob bytes, not what the guest OS
  actually gets in its `_CRS`.
- **Firmware measurements are mirrored to the vTPM** (G60), upstream measures RTMR only. The vTPM
  mirror is behind the G46 gate.

### 3.3 The host-controlled measurement gate (must be checked, cannot be checked from the quote alone)
The host's `FirmwareVersion` PvUefi variable decides which TPM/vTPM measurements happen, in both
PEI (`Tcg2Pei`) and DXE (`Tcg2Dxe`), via `ShouldProcessHashExtendEvent` (G46; gate @image 0x10765,
callers @0x147a4/0x14982):
- If `FirmwareVersion` present: every event processed **except** PCR0 EV_EFI_PLATFORM_FIRMWARE_BLOB
  and PCR0 EV_POST_CODE.
- If absent: **only** EV_EFI_GPT_EVENT, any PCR > 6, EV_S_CRTM_VERSION on PCR0, and
  EV_EFI_BOOT_SERVICES_APPLICATION on PCR4 are processed.
- A dropped event logs "...is disabled for PcrIndex %x, Event %x" and **returns EFI_SUCCESS**, so
  the caller believes it was measured.
This gate is on the vTPM path only; the RTMR path has no such gate (TdTcg2Dxe). A verifier relying
on the vTPM quote therefore cannot, from the quote alone, tell whether events were dropped; it must
corroborate with the RTMR/CCEL record where the same event type also lands in an RTMR.

### 3.4 What is outside every measurement (host-controlled, unattested)
Memory map (`etc/e820`, `etc/mmcfg_mem_reservation`, TD HOB, PlatformInfoHob), PCI windows
(`etc/pci-crs-whitelist`, `X-PciMmio64Mb`, the installed ACPI `_CRS`), SMBIOS, Secure Boot verdicts
and key material (host-served), boot steering (port 0x504, CSM switches), early DMA (`goog/early-pci`),
and which NVMe disks are usable (G17). A relying party must treat all guest-visible platform
configuration as host-chosen unless it appears in MRTD or an RTMR.

--------------------------------------------------------------------------------------------------
## 4. Additional findings, ranked

**F1 (review, verified). PCR0 firmware events have no RTMR home; their only measured copy is the
host-gatable vTPM.** `MapPcrToMrIndex` sends PCR0 to MRTD (`TdTcg2Dxe.c:966`), and
`TdHashLogExtendEvent` rejects MRTD extends (`:1358-1361`). So the CRTM version (G44), the GCE
NonHostInfo CC-type event (G35), and PCR0 firmware-blob / POST-code events are **absent from RTMR0-2
and the CCEL**. Their only measured record is the vTPM PCR0 leg (G60), which the host can suppress
via the G46 gate. A relying party using TDX attestation (MRTD + RTMRs) alone therefore gets **no**
runtime-measured firmware-identity or CC-type event, and the vTPM copy is not trustworthy without
separately proving the G46 gate was open. Evidence: the three cited lines + G35/G44/G46/G60.
This consolidates known pieces into a verifier-breaking consequence that none of the individual
rows state.

**F2 (review, verified; upstream-inherited). MRTD covers only the BFV; the CFV (Secure Boot
default keys), TD HOB, and temp memory are not in the launch measurement.**
`IntelTdxMetadata.asm:66-112`: only `_Bfv` has `ATTRIBUTES_EXTENDMR`. Material because a reader may
assume MRTD covers the firmware's Secure Boot trust anchors; it does not (and B13 shows Secure Boot
is host-delegated regardless). Mark as upstream OVMF TDVF behaviour, reproduced unchanged; include
so verifiers do not over-trust MRTD.

**F3 (low/review, verified + inferred). Additional unmeasured host inputs that shape the guest
platform:** SMBIOS tables from `etc/smbios/*` are installed with no measurement
(`SmbiosPlatformDxe/Qemu.c`, no TpmMeasure call); the 64-bit PCI MMIO aperture size comes from
`opt/ovmf/X-PciMmio64Mb` (consumed in `AcpiPlatformDxe`/`PciHotPlugInitDxe`) and the memory map from
`etc/e820`/`etc/reserved-memory-end`, none measured [unmeasured inferred from absence of a measure
call on those paths]. Extends the G19/G48 "host shapes unmeasured platform config" theme to SMBIOS
and the 64-bit aperture. Suggest folding into the existing G48 row or a short new row rather than a
separate critical.

**F4 (review, framing of G54). The TD HOB is never measured, so the host's memory-acceptance and
resource map are entirely unattested.** G54 is already critical for the acceptance *policy*; the
measurement angle (TD_HOB not in MRTD per `IntelTdxMetadata.asm:98-104`, and SEC acceptance runs
before any RTMR) is worth stating explicitly in the G54 row for verifier readers.

--------------------------------------------------------------------------------------------------
## Verified vs inferred
- **Verified from source/disasm this pass**: MRTD metadata (BFV-only); PCR->MR map and the MRTD
  reject; G31 separator register; the ACPI blob measured into RTMR0 before patch (with the in-source
  "will be updated" comment); MeasureHandoffTables scope; SMBIOS has no measure call; the fw_cfg name
  inventory; X-PciMmio64Mb consumers.
- **From reproduced ledger (PATCHES/SECURITY)**: G16, G19, G21, G24, G28, G33, G35, G36, G38, G39,
  G40, G42/43, G44, G46, G48, G54, G60, U28, B7, B13.
- **[inferred]** and so marked: CPUID/MSR #VE host-controllability (TDX architecture, not a traced
  #VE leaf list in the repro); unmeasured status of e820/reserved-memory/tpm-config/X-PciMmio64Mb
  (from absence of a measure call on the path, not an exhaustive trace).
