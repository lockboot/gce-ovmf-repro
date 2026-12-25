# Security findings: Google GCE TDX firmware

What Google changed relative to upstream edk2 that matters for trusting GCP TDX, found while reproducing
the image from source (see README.md for the project and PATCHES.md for the full ledger). The threat model
is TDX's: the host (hypervisor and VMM) is untrusted, and the TD's launch measurement (MRTD) plus its
runtime measurements (RTMRs, and the vTPM where used) are what a verifier relies on.

"Verified" means reconstructed from the image and confirmed by an identical build of that code;
"observed" means read from the image's code and strings but not yet rebuilt. Each item links to its
ledger entry in `PATCHES.md` (Security column: critical / review); the per-module delta log there lists
every difference from upstream found so far.

## Malicious hypervisor: risk summary

This section synthesizes the per-finding entries below from the one angle that matters for TDX: what a
malicious hypervisor/VMM can and cannot do to a guest running this firmware.

**What the host cannot do (the anchor holds).** It cannot forge the firmware's code identity: MRTD is
the TD launch measurement the TDX module computes over the firmware code volume (the BFV only; verified
from the shipped `.fd` metadata), it cannot be extended at run time, and the host cannot fake it. A
relying party that pins the exact firmware measurement (e.g. against Google's `gce-tcb-verifier`
endorsement) therefore knows which firmware ran. It cannot rewrite the firmware's RTMR measurements
(append-only; no forge/suppress, and PE-image measure==execute holds with no TOCTOU), so what was
measured is trustworthy if the verifier replays the full log rather than checking for event presence.
And it cannot read TD memory directly (the TDX hardware guarantee, not this firmware's doing).

**What the host can do (the risk), worst first.**
1. *Control the entire boot environment, almost none of it measured.* Secure Boot is fully delegated to
   the host (B13), so it offers no protection against the host; UEFI variables are host-served and the
   variable-lock API delegates its own enforcement to the host (G21/G23), so it provides no integrity;
   the memory map, PCI resource windows, SMBIOS, ACPI tables, boot device and boot-loader selection are
   all host-shaped and not in MRTD/RTMR (G48, G19, G17, G38, and the measurement-map entries). MRTD
   attests the firmware *code*, not the *environment it executed in*.
2. *Steer or suppress the measurement record that would reveal tampering* (G46). By supplying or
   withholding the `FirmwareVersion` variable the host chooses which TPM measurements happen, down to a
   minimal allowlist, and skipped events still return success. Firmware PCR0 events map to the
   unextendable MRTD and so have no RTMR home; their only runtime-measured copy is the vTPM leg, which
   runs through the host-controlled G46 gate. A verifier attesting from the RTMRs or the event log alone
   can see a clean-looking record the host steered; the defence is to pin firmware identity from MRTD
   directly and not trust the vTPM/event-log copy without establishing the gate was open.
3. *Read firmware memory through the interface, and crash the guest.* The PvUefi reply path trusts
   host-returned sizes and pointers. X509GetTbsCert (F2) lets the host make the firmware perform an
   arbitrary-address, arbitrary-length read during Secure Boot cert handling; but the bytes are hashed
   in-guest with local BoringSSL and compared against dbx, never staged to the host, so the realized
   capability is a boot-time crash/DoS plus a dbx-membership oracle useless for exfiltration - NOT a bulk
   read of guest memory by the host. GetVariable (F1), via the two-call pattern, over-reads firmware
   memory into the caller, and after `SetVirtualAddressMap` that caller is the OS kernel's runtime
   `GetVariable`, so it discloses memory to the guest *OS* (not to the host) - the wrong direction for a
   host attacker, though still a firmware->OS leak. F4 and the GPT parser (CVE-2024-13745) add further
   read/DoS surface. Two bounds from the full 11-call PvUefi review: no call copies host-chosen arbitrary
   guest memory back to the host (the staged crypto buffers are caller-sized), and no memory-*write* /
   code-execution primitive exists through the interface (the GPT OOB write is not reachable; the other
   calls are read or telemetry). So the interface risk is firmware disclosure and denial of service, not
   a host bulk-read of guest memory and not host code execution in the firmware.
4. *Denial of service* — trivial and uninteresting in the confidential-computing model, since the host
   can always deny service.

**Bottom line.** The TDX hardware floor holds and the firmware's code identity is pinnable from MRTD, but
this firmware reaches outside the TD for nearly everything it trusts (Secure Boot, variables, platform
configuration) and measures almost none of it, while trusting host-supplied data enough to be made to
leak its own and the guest OS's memory. The realistic malicious-hypervisor risk is therefore that
attestation can look clean while the host fully controls what the firmware boots and trusts, plus a
concrete memory-disclosure channel (F2 above) against the guest. A relying party must pin firmware
identity from MRTD, replay the full measurement log, and establish the G46 gate state -- and treat
everything after the measured boot as host-mediated.

Critical:
- **Secure Boot verification is delegated to the host** (B13; reconstructed from source with PvUefiLib, G21). The image's
  `BaseCryptLib` PKCS#7, X.509 and Authenticode functions send the data to the hypervisor through
  `PvUefiLib` (I/O port 0xAD80 and a shared request buffer) and use its verdict; for Authenticode the
  guest's clock is sent along. UEFI variables are also served by the host. In the TDX threat model the
  host is untrusted, so the host decides what passes Secure Boot.
  The trust decision is a pure host boolean end to end: the only live consumer of a host-returned
  signature verdict is `DxeImageVerificationLib` at image load (via SecurityStubDxe -- the sole module
  that links the delegating crypto; `SecureBootConfigDxe` is absent, `Pkcs7VerifyDxe` is not in the FDF,
  and `AuthVariableLib` is inert because variables are host-served and GCE TDX runs no SMM). It uses the
  delegated `AuthenticodeVerify` for the PE verdict and `Pkcs7GetSigners`/`X509GetTbsCert` for the
  db/dbx hash checks, while the local cert-chain functions (`Pkcs7Verify`, `X509VerifyCert`/`Chain`) are
  stubbed `ASSERT(FALSE); return FALSE` -- so the firmware performs no independent asymmetric check that
  could constrain the host, and the db/dbx/PK/KEK it compares against are themselves host-served.
  **Crucially, the host controls the verdict but not the measurement.** Every image that loads -- whether
  the host forged a "valid" or took the normal or G38 shim-fallback path -- is measured into RTMR1 by
  `DxeTpm2MeasureBootLib`, an independent `Security2` handler using local SHA, append-only, with
  measure==execute and no TOCTOU (see the in-guest-attacker entry). There is no verdict-gated side effect
  that escapes measurement (MokList/MokListX have no firmware consumer; they are host-served variables
  used later by shim, which is itself measured). So B13 is Secure Boot *policy* theater -- the host picks
  pass/fail -- but it is **not** a path to running unmeasured code: a relying party that replays the
  RTMR/CCEL sees exactly what ran. The delegation only misleads a verifier that trusts a host-influenced
  "Secure Boot on / image verified" claim (both the `SecureBoot` variable and the verdict are
  host-controlled) instead of judging the measured image list; the measured-boot record itself is sound.
- **Host supplies the measured firmware version** (G21): PvUefiLib reads the host variable
  `FirmwareVersion` and builds the "GCE Virtual Firmware v%u" string, which Tcg2Pei extends into PCR0 as
  the CRTM version (G44) in place of the built-in version string, so the host chooses that PCR0 event.
  The host controls this event in both states: with a version it is the "GCE Virtual Firmware v%u"
  string; with no version (`FirmwareVersion` absent or 0) `PvUefiGetFirmwareInfo` returns an empty
  string and the G46 absent-policy still keeps the CRTM-version event on PCR0, so an empty CRTM record
  is measured while the rest of PCR0 collapses. `Tcg2Pei.c:569` `MeasureCRTMVersion` extends
  `PvUefiGetFirmwareInfo()` with `EventSize = StrSize(FirmwareInfo)`; the version-present flag sits at
  offset 0x80 of that structure and is the byte the G46 gate reads (image: the getter is `sub_8cda3a`,
  called from the gate at Tcg2Pei `0x8cf88e`).
- **TDX shared/private page conversion rewritten** (G30; reproduced): BaseMemEncryptTdxLib retries the
  MapGPA host call itself and re-accepts pages directly instead of through the memory-accept protocol;
  this code decides how guest memory is handed to and taken back from the host.
- **Host-visible request region** (B7; DxeIpl part reproduced, G29): PlatformPei publishes a fixed
  region at 0x1600000 (128 KiB) that DxeIpl maps shared next to the GHCB (no SEV encryption bit, or
  the TDX shared bit); every PvUefiLib request and reply
  crosses it.
- **GSetup** (G20; reconstructed, not yet byte-identical): enrolls PK, KEK, db, dbx, MokList and
  MokListX from files under `EFI\Google\GSetup` on a disk, and sets up boot entries, when PK is not set.
- **Boot separator measured into a different RTMR** (G31; reproduced): TdTcg2Dxe extends the
  ready-to-boot separator with index 2 instead of upstream's 1, so attestation verifiers built for
  upstream OVMF's RTMR layout will not match GCE's event log without adjusting.
- **SEV-SNP / SVSM code ships in the TDX image but is inert on a TD** (audit): every
  SEV path is gated by CPUID 0x8000001F or the #VC vector, neither of which leads into SEV code on a
  correctly configured TD. Verifiers should check that the measured TD configuration has CPUID
  0x8000001F's SEV/SNP bits clear. On the TD entry path nothing SEV-specific runs before the firmware
  knows it is a TD (reset vector and earliest SEC reviewed). Details:
  `notes/svsm-tdx-reachability.md`.
- **Host decides which TD memory SEC accepts** (G54; reconstructed): SEC accepts only unaccepted memory
  ranges the host flags (resource attribute bit 28) in the TD HOB, up to 2 TiB. The TD HOB is
  itself never measured - the TDVF metadata adds it with attribute 0, so it is not in MRTD
  (`IntelTdxMetadata.asm:98-104`), and SEC consumes it before any RTMR exists - so the host's
  per-range acceptance decisions and the resource map it supplies are entirely outside the TD
  attestation.
- **TdxDxe adds TDX features not in upstream** (G16; source reconstructed, functionally equivalent): at boot the
  firmware generates a TD report, shares a buffer with the host and asks the VMM for a TD quote
  (GetQuote), then unshares and frees the buffers, so the guest keeps nothing from the round trip. It
  also turns on TDX reduced-#VE mode and topology enumeration when TD features0 offers them, and checks
  the VMM's x2APIC ID configuration. About 275 lines of Google code inlined into the TDX DXE entry point.
- **Unreviewable binary in the measured image** (B3, F4): the CSM (SeaBIOS) blob. Every other module
  now has published source (PvUefiPei, PvUefiRuntimeDxe and TrEEAcpi were binary stand-ins until
  2026-12-23).

- **The PvUefi request buffer is host-shared memory** (G40 rev 2): in PEI the firmware converts the
  128 KiB PvUefi request buffer at 0x1600000 to host-shared (TDX MapGPA; SEV C-bit cleared) and reserves it
  from the OS. In a confidential guest every boot-time PvUefi request and reply passes through it; the
  runtime path after SetVirtualAddressMap uses the XMM transport instead (G33).

- **Host controls a GetVariable reply length into a fixed firmware buffer** (G21; verified against the
  image). `PvUefiGetVariable` copies `mRequest.u.GetVariable.DataSize` bytes of the host's reply out of
  the 0x14480-byte shared response field into the caller's buffer, bounding that length only against the
  caller's buffer size and never against the response field itself or the negotiated maximum
  (`PvUefiMaxDataSize`, at most 0x1447c). In the image the response path has the caller-size comparison
  (PvUefiPei `sub_89cb7d`, `cmpq` at 0x89971f) and no 0x14480-or-maximum bound. Because a caller sizes its
  buffer from the host's own first reply (the standard two-call `GetVariable` pattern), a host that then
  reports a length above 0x14480 makes the guest read past the response field, through the 4 KiB guard
  page, into adjacent firmware memory, and copy it to the caller. After `SetVirtualAddressMap` the same
  getter is the OS's runtime `GetVariable`, so this host-triggered out-of-bounds read also occurs in the
  OS kernel's address space, not only at boot. Note the fixed size of the shared request block does not
  bound this: the only host-chosen quantity that has to fit in the 0x14480 field is the *reply data*, not
  the returned *length*, which is an unclamped `UINTN`; and because the two-call pattern lets the host
  set the caller's buffer size (hence the copy length) on the first reply, the over-read extends a
  host-chosen distance past the block into adjacent memory rather than being capped at the block size.
  (The send path does clamp the request to `PvUefiMaxDataSize`; the asymmetry is that the reply length is
  never re-clamped. By contrast `Pkcs7GetSigners` has the same host-returned-length wire field but copies
  back using the caller's own sizes and routes the host length only to a release-stripped assert, so the
  missing clamp here is a genuine omission, not a house style.)

- **Host controls the delegated X.509 TBS-certificate pointer and length** (B13/G21; verified against the
  image, `sub_407462` / SecurityStubDxe 0x7462). When the guest delegates `X509GetTbsCert` to the host it
  computes the caller's TBS-certificate location as `Cert + (host_pointer - shared_copy_base)` and takes
  the host's returned length, checking neither the offset nor the length against the certificate buffer
  (image 0x750d-0x7528: load host pointer, subtract the shared base, add the caller's `Cert`, store, then
  store the host length, with only the success-status gate before it). A malicious host returns an
  arbitrary offset and length, so the caller - which hashes the returned TBS certificate as part of
  Secure Boot - reads out of bounds at a host-chosen address. This is a concrete memory-safety
  consequence of the already-noted host delegation of Secure Boot (B13).
  What the host gains from this read was traced to its consumers, because the primitive only matters if
  the bytes reach the host. They do not. The TBS hash runs in-guest with local BoringSSL
  (`BaseCryptLibPvUefi` builds the local `CryptSha256.c`/`CryptSha512.c`; only the public-key functions -
  `CryptX509PvUefi`/`CryptPkcs7VerifyPvUefi`/`CryptAuthenticodePvUefi` - delegate, and there is no hash
  selector in the PvUefi call set), so the host-controlled `TBSCert[0..TBSCertSize]` is never staged to
  shared pages; the digest is compared locally against the (host-served) dbx. Only one consumer is live
  on a GCE TD - `DxeImageVerificationLib` at signed-image load with Secure Boot on (the sole
  `BaseCryptLibPvUefi` user is SecurityStubDxe; `SecureBootConfigDxe` is absent, `Pkcs7VerifyDxe` is not
  in the FDF, and `AuthVariableLib` is inert because variables are host-served and GCE TDX runs no SMM).
  So the realized capability is a host-triggered firmware arbitrary-address **read consumed in-guest**:
  a boot-time crash / denial of service (low in the CC model) plus a dbx-membership oracle that is
  useless for exfiltration (the host would have to know the memory contents already to seed dbx with the
  matching hash), layered on Secure Boot that the host already controls (B13). It is NOT a bulk
  arbitrary-read of guest memory by the host; it would be Critical only if a live consumer hashed the
  TBS bytes through a host-delegated SHA, and no such instance exists. (Severity pending triage; this
  analysis argues Review rather than Critical.)

Review:
- **Missing upstream security fixes** (U-v): the image has the January 2024 PixieFail fixes
  (CVE-2023-45234/45235) but not the May 2024 ones, CVE-2023-45236 (predictable TCP initial sequence
  numbers) and CVE-2023-45237 (weak network PRNG); the network stack is little used at boot.
  Also absent: `fecf55a66a` (SEV-ES/SNP #VC still lets the host emulate the local APIC page, U52-v).
  Present: both 2024 GHCI register-exposure fixes (`07c49d5d40`, `a1a6da80aa`, U42), so no TDVMCALL
  path exposes RBP to the VMM (an earlier version of this README said the CPUID path did; that was
  our build, not the image).
  Present, though missing from edk2-stable202302: `c212fec9cf` (U41), without which the SEV-SNP SEC
  pre-validation check never terminates a non-VMPL0 guest that has no SVSM. A plain
  stable202302 build of this firmware would carry that bug; GCE's image does not.
- **Host-controlled switches** read from fw_cfg into PCDs (B7; G11 verified):
  `etc/csm-boot`, `etc/disable-csm` (legacy BIOS boot in a confidential-VM image) and `goog/early-pci`;
  when the host sets `etc/csm-boot`, BDS also skips the UEFI platform-recovery and default-boot
  fallback after a failed boot (G24 rev 6);
  plus `etc/networking`, which decides whether the virtio-net driver loads (G5; reproduced).
- **Host-controlled ACPI PCI resource windows sit outside the attestation** (G19; confirmed end to end): the loader measures the ACPI blobs into RTMR0
  (EV_PLATFORM_CONFIG_FLAGS, "ACPI DATA") when they are downloaded, before the GCE commands
  AddPciHoles / AddPciRootStage1/2 patch host-supplied PCI MMIO windows and the allowlist from fw_cfg
  `etc/pci-crs-whitelist` (up to 11 root-bridge _CRS windows) into them, and the allowlist file is never
  measured. The allowlist entries are clamped to the PCI root-bridge windows the firmware configured
  (G19 rev 3), so they cannot widen beyond those, but those windows are themselves derived from host
  platform data (memory map, fw_cfg) outside MRTD. A malicious hypervisor can change the guest's PCI
  _CRS resources without changing the TDX measurement (GCE also logs these blobs to the vTPM, G60, but
  that leg is subject to the host-controlled G46 gate): TdTcg2Dxe does not re-measure the installed ACPI tables, and runtime-generated tables are
  not in MRTD. The same gap is reported fixed in Google's Project Oak stage0 (project-oak/oak#5203;
  not verified here).
- **The host decides which TPM measurements happen** (G46, revs 1-3; image-verified, policy exact):
  both Tcg2Pei (PEI) and Tcg2Dxe (DXE) check whether the host supplied a firmware version (PvUefi
  variable FirmwareVersion). If it did, PCR0 firmware-blob and POST-code events are skipped; if not,
  everything except GPT, PCRs above 6, the CRTM version and boot applications on PCR4 is skipped.
  Skipped events are not extended or logged, yet the call returns success. A malicious host can
  therefore steer the guest's TPM measured-boot record from the first PEI measurement on. (This is
  the TPM path; the TDX RTMR path, TdTcg2Dxe, has no such gate.) The gate is confirmed in the image
  at Tcg2Pei `0x8cf88c`: `callq 0x8cda3a` (PvUefiGetFirmwareInfo), `cmpb $0,0x80(%rax)` (version
  present), then the present branch `(PcrIndex!=0) || (EventType != 0x80000008 && != 0x1)` and the
  absent branch `(EventType==0x8 && PCR0) || (EventType==0x80000006) || (PcrIndex>6) ||
  (EventType==0x80000003 && PcrIndex==4)` -- immediate-for-immediate the reconstructed policy.
- **PvUefi runtime calls after the OS starts** (G33; reconstructed): on a confidential guest the
  runtime variable services still go to the host. On TDX the request and response travel in the XMM
  registers of a TDVMCALL (no shared memory buffer; the host sees the contents, as with any host call);
  on SEV they cross I/O port 0xAD90 in the clear.
- **Every loaded module reported to the host** (G42, G43; reconstructed): DxeCore sends each image's
  name and load address to the hypervisor over the PvUefi interface as it loads. Per G43 rev 2 the
  CoreLoadPeImage load-reporting block sits inside `DEBUG_CODE`, so in a RELEASE build it is compiled
  out and this telemetry does not reach the host; it is a G->H report only (no host return value), so
  gating it off only reduces what the host learns and changes nothing about guest trust.
- **Host-supplied measured-boot events** (U28; upstream): PlatformPei turns fw_cfg
  `opt/org.tianocode/sp800155evt/%d` files into SP800-155 platform-ID events for the TPM event log.
- **Host confines PCI MMIO allocation** (G36; reconstructed): PciHostBridgeDxe allocates 32-bit PCI
  MMIO only inside windows the host lists in fw_cfg `etc/pci-crs-whitelist`.
- **Host-driven ACPI table loader extended** (G19; observed): QemuFwCfgAcpiPlatform accepts new GCE
  loader commands from the host (PCI root/hole patching, byte dumps, compare-only), reads a PCI resource
  whitelist from fw_cfg, and rewrites the DSDT per PCI bus.
- **Host can enable DMA for every PCI device early** (G28; reproduced): when the
  host sets fw_cfg `goog/early-pci` to 1, PciBusDxe turns on bus mastering (plus I/O and memory
  decoding) for every PCI device during enumeration; PciBusDxe also keeps PCI bus numbers the host
  already programmed into bridges.
- **Host decides which NVMe disks the firmware uses** (G17; reproduced): Google NVMe controllers marked
  "not a boot disk" in a vendor-specific PCI capability are skipped by the NVMe driver.
- **Host-enabled boot-loader selection from disk contents** (G38; reconstructed): when the host offers
  a PvUefi feature bit, the firmware emulates shim's fallback loader: it reads `\EFI\<dir>\BOOTX64.CSV`
  from the first EFI volume and adds a boot option at the front of BootOrder for the file named there,
  checking only that its size and first 4000 bytes match `\EFI\BOOT\BOOTX64.EFI`; the label and load
  options come unchecked from the CSV. Secure Boot still applies when the image loads.
- **Host can stall and steer boot** (G24, G39; reconstructed): before starting a boot image the firmware
  writes to I/O port 0x504 and waits for the host's answer; fw_cfg `etc/csm-boot` / `etc/disable-csm`
  decide whether UEFI or legacy options boot; `etc/uefi-ignore-injected-kernel` switches off the legacy
  kernel loader that runs when Secure Boot rejects a `-kernel` image.
- **Confidential-computing detection** (G0, G10 verified): TDX detection uses a cached
  `TdIsEnabled()`, and the SEV attribute is probed from CPUID 0x8000001F and the SEV_STATUS MSR instead
  of the platform PCD.
- **Assertion reporting to the host** (G1; verified): ASSERT messages go to I/O port 0x504 and an
  assertion can reset the guest.
- **Firmware measurements also go to the vTPM, behind a build-time flag** (G60): on a TD,
  DxeTpmMeasurementLib extends each measurement into the RTMR and then the vTPM (upstream: RTMR only).
  The vTPM leg passes through Tcg2Dxe and therefore the host-controlled G46 gate; the RTMR leg does not.
- **Confidential-computing type in PCR0** (G35): Tcg2Pei logs a "GCE NonHostInfo" event (SEV-SNP, SEV-ES,
  SEV, TDX or none) into PCR0.
- **Host shapes the guest memory map through fw_cfg** (G48): `etc/mmcfg_mem_reservation` moves the 32-bit
  PCI aperture base up by 256 MiB and reserves the gap; the aperture ends at 0xFEBFF000 rather than
  upstream's 0xFC000000. Neither fw_cfg read is measured: QemuFwCfgLib has no measurement hook, so this holds for every
  host fw_cfg item the firmware consumes (the lone exception being the ACPI loader blobs, which are
  measured into RTMR0 at download and then patched, G19); on TDX the resulting map is not in MRTD.
- **Boot failure reported to the host** (G24 rev 5): on the final unable-to-boot path BdsEntry reports the
  failure through PvUefi (LogBootInfo event 0) and writes 6, 2, 2 to I/O port 0x504.
- **Firmware PCR0 events are absent from the TDX RTMRs; their only measured copy is the host-gatable
  vTPM** (measurement map; builds on G35, G44, G46, G60). `TdTcg2Dxe` maps PCR0 to the MRTD
  (`MapPcrToMrIndex`, `TdTcg2Dxe.c:966`), and the MRTD cannot be extended at run time:
  `TdHashLogExtendEvent` rejects it outright ("MRTD cannot be extended in TDVF",
  `TdTcg2Dxe.c:1358-1361`). So the CRTM version (G44), the "GCE NonHostInfo" confidential-computing
  type (G35), and the PCR0 firmware-blob and POST-code events have no RTMR home and never appear in
  RTMR0-2 or the CC event log. Their only measured record is the vTPM leg of
  `DxeTpmMeasurementLib` (G60), which runs through `Tcg2Dxe`/`Tcg2Pei` and therefore through the
  host-controlled G46 gate. A relying party that attests from MRTD and the RTMRs alone sees no
  runtime-measured firmware-identity or CC-type event; the vTPM copy is not trustworthy without
  separately establishing that the G46 gate was open. Firmware identity must be pinned from MRTD
  (the firmware code volume) itself.

- **The TD launch measurement covers only the firmware code volume** (measurement map; upstream OVMF
  TDVF layout, image-verified). The TDVF metadata
  (`OvmfPkg/ResetVector/X64/IntelTdxMetadata.asm:66-112`) marks only the BFV with
  `TDX_METADATA_ATTRIBUTES_EXTENDMR`; the CFV (which holds the Secure Boot default PK/KEK/db/dbx),
  the TD HOB, the OVMF page tables and the temp-memory regions are added to the guest but carry
  attribute 0 and are **not** in MRTD. Confirmed by parsing the metadata table directly out of the
  shipped firmware (`images/gce-ovmf-tdx-624ac419.fd`, 'TDVF' signature at file offset 0x1ff790, v1,
  6 sections): BFV attr 0x1 (EXTENDMR), CFV / TD-HOB / page-table / temp-memory sections all attr 0. A verifier should not read MRTD as covering the firmware's
  Secure Boot trust anchors or any host-supplied handoff data: it is the code image only. (Secure
  Boot is host-delegated regardless, B13, so the unmeasured CFV defaults are moot for Secure Boot;
  this is about not over-trusting MRTD.)

- **Host platform inputs beyond ACPI are unmeasured** (measurement map; extends G19, G48). The
  fw_cfg transport has no measurement hook (`OvmfPkg/Library/QemuFwCfgLib` contains no
  measure/extend call), so every host fw_cfg item is consumed unmeasured unless its caller measures
  it explicitly; the only fw_cfg data extended into a measurement is the ACPI loader's blobs (G19,
  into RTMR0 at download), and those are patched with host values *after* the measurement. Among the
  unmeasured host inputs: the SMBIOS tables from `etc/smbios/*`, installed by `SmbiosPlatformDxe` as
  an OS-visible configuration table with no measurement call; and the size of the 64-bit PCI MMIO
  aperture from `opt/ovmf/X-PciMmio64Mb`. These join the already-noted unmeasured memory-map and PCI
  inputs (G48 `etc/mmcfg_mem_reservation`, G19 `etc/pci-crs-whitelist`); on a TD none are in MRTD.
- **An in-guest attacker cannot forge or suppress the firmware's measurements, only append after them**
  (in-guest threat arm; verified from source, with Intel-TDX-module facts marked [spec]). This is the
  other jaw of the threat model: a party controlling the guest OS, bootloader, disk and boot variables.
  Findings: (1) the MRTD is immutable at run time -- the firmware rejects extending it
  (`TdTcg2Dxe.c:1358-1361`) and the guest's `TdExtendRtmr` only touches RTMR0-3 (`Rtmr.c:40-90`,
  `Index < RTMR_COUNT`). (2) RTMR0-3 are not firmware-exclusive: `TDG.MR.RTMR.EXTEND` accepts any
  index 0-3 and the TDX module does not gate the caller [spec], so the OS can extend RTMR0/1 too -- but
  extends are append-only and there is no guest-triggered RTMR reset [spec], so the attacker can
  **append** after the firmware's events but cannot rewrite or remove them. (3) No firmware measurement
  service survives ExitBootServices: `CcMeasurement` (TdTcg2Dxe) and `Tcg2` (Tcg2Dxe) are both
  `DXE_DRIVER` boot-services protocols, no runtime measurement driver, and the firmware does its final
  extend at `OnExitBootServices` (`:2224`). (4) Measure==execute, no TOCTOU: `DxeCore`
  `CoreLoadImageCommon` reads the image once into `FHand.Source` and hands that same buffer to both
  `gSecurity2->FileAuthentication` and the PE loader (`Image.c:1250/1278/1384`), and
  `DxeTpm2MeasureBootLib` measures the passed buffer without re-reading (`:789-857`); the G38 shim
  size+4000-byte compare is an admission gate, not the measurement, so a disk swap changes which image
  boots but not what is measured. (5) No functional capsule/FMP write path: `CapsuleLib` is
  `DxeCapsuleLibNull` (UpdateCapsule -> `EFI_UNSUPPORTED`), no FmpDxe/EsrtDxe, BFV immutable at run time.
  **Consequence for verifiers:** replay the full CCEL into RTMR0-2 rather than checking for the presence
  of individual events, and treat any RTMR extend after the firmware's ExitBootServices event as
  untrusted guest-originated. The RTMR0/1 caller-authority gap is an Intel TDX-module property, not a GCE
  defect, and is neutralised by append-only + full-log replay.
- **Unfixed GPT-parser flaws in the measured-boot path** (CVE-2024-13745 and GHSA-xvv8-66cq-prwr;
  verified from source). `DxeTpm2MeasureBootLib` carries its own inline GPT parser, `Tcg2MeasureGptTable`
  (`DxeTpm2MeasureBootLib.c:130`), reached in BDS from `DxeTpm2MeasureBootHandler` (`:701`) whenever a
  loaded image's device path has a Media HardDrive node: it measures the boot disk's GPT once, before
  the OS, as `EV_EFI_GPT_EVENT` into PCR5 / RTMR1. The boot disk is attacker- or host-controlled, and
  upstream's fixes are absent (the shared `MdeModulePkg/Library/GptLib` that upstream extracted does not
  exist in the tree; the only pre-use check here is `SizeOfPartitionEntry != 0` at `:207` -- no
  signature, `Header.CRC32`, partition-array CRC or `MyLBA` validation). Two defects: (1) CVE-2024-13745,
  *measure != use* -- because this CRC-less parse is independent of `PartitionDxe`, the GPT measured into
  RTMR1 can differ from the table the system validates and uses; (2) GHSA-xvv8-66cq-prwr, an integer
  overflow -- `AllocatePool(NumberOfPartitionEntries * SizeOfPartitionEntry)` at `:216` is an unchecked
  32-bit `UINT32 * UINT32` multiply that can wrap. The realistic outcome is an out-of-bounds read: the
  entry-count loop (`:240-246`) walks the full untrusted `NumberOfPartitionEntries` and, for any input
  that would wrap the allocation, must traverse a >4 GiB contiguous region that no DXE heap or (on a TD)
  accepted-memory layout provides, so it page-faults and aborts the boot. The out-of-bounds *write* at
  `:280` is **not reachable**: the pure-read count loop completes before any allocation or copy, and the
  same oversized product that would truncate the later copy length forces that >4 GiB read to fault
  first (source-level ordering proof, not an executed test). **Rating: Review.** On a confidential guest
  a boot-time denial of service is low impact (the host can already deny service), and the measure-vs-use
  divergence concerns a disk that is attacker-controlled and outside MRTD to begin with. It would escalate
  to Critical only if the `:280` write were shown reachable -- i.e. a mapped, accepted, >4 GiB readable
  region after the entry pointer -- which the analysis argues does not exist. Still a genuine unfixed
  post-202302 flaw on a reachable guest/host -> firmware path, and the one GPT-specific exception to the
  measure-equals-execute property established for PE images above.
- **GetNextVariableName trusts the host to terminate the returned name** (G21; verified against the image,
  `sub_89cd59`). The guest takes `StrLen` of the host-written 0x80-CHAR16 name field with no guarantee the
  host placed a terminator within it, so a host that omits one reads past the field. The over-read is
  in-guest and bounded by adjacent memory, and the subsequent length-checked copy limits what reaches the
  caller, so the effect is a firmware over-read rather than a caller-buffer overflow.

- **Lower-severity PvUefi host-interface observations** (G21; verified against the image). The per-call
  status word (`PVUEFI_REQUEST_HEADER.RequestSize`) is read again after it is validated, a benign
  time-of-check-to-time-of-use on the host-shared field (the second read only becomes the returned
  status; no memory-safety effect). `QueryVariableInfo` passes the host's maximum and remaining storage
  figures to the caller unchecked (only the maximum-variable-size is capped to `PvUefiMaxDataSize`). The
  host's negotiated feature word (reg 3, masked to 0x3F0000) selects the request-size cap and the
  fallback-emulation / SNP-AP policy bits; the size cap stays within the response field. None of these
  reaches a memory-safety boundary on its own.
- **The variable-lock API delegates its own enforcement to the untrusted host** (G21/G23; reconstructed
  from source). GCE replaces upstream's firmware-enforced `EDKII_VARIABLE_LOCK` / VariablePolicy with its
  own `PVUEFI_VARIABLE_LOCK_PROTOCOL` (`GooglePkg.dec`, implemented in `PvUefiRuntimeDxe.c:67-75`), whose
  single method sends the lock request -- variable name and vendor GUID -- to the host over PvUefi call
  `RegisterLockedVariable` (selector 0xc). Because the variable store itself is host-served (B13), a
  caller that "locks" a variable is relying on the hypervisor to honour the lock: a malicious host can
  ignore it and continue to accept writes or serve different values. The call is memory-safe (a bounded
  guest->host copy, status back), but as an integrity control it provides no integrity against a
  malicious host on a confidential guest. This extends the Secure-Boot delegation observation (B13) to
  the variable-lock interface. (A full per-call review of the PvUefi interface -- all 11 guest calls --
  found no memory-safety issue beyond F1/F2/F4 above; notably `Pkcs7GetSigners` has the same host-
  controlled-return-size wire shape as F1 but correctly bounds the copy by the caller's sizes, so F1 and
  F2 are genuine omissions rather than a uniform design choice.)
- TDX/SEV interface backports (U1, U6, U9, U10, G2, G4, G7), host-supplied measurement inputs (U2), the
  crypto implementation (BoringSSL, B6/B11) and the TPM configuration (B8, B12).

## Known unknowns

Places where the reproduction matches the image's bytes or behaviour but some of Google's source is not
visible to us. A security reader should treat these as unreviewed.

- **SEV #VC handler, 35 lines** (G72): Google's `CcExitVcHandler.c` has 35 more lines before
  `VmgExitIssueAssert` than upstream plus our backports. No reproduced module contains code from them, so
  they are comments, a header, a disabled block, or code every module strips; we reproduce only the count.
- **Placeholder declarations and lines** ("(placeholder, ours)" in the source): where the image proves how
  many AutoGen declarations or source lines exist but not which, we insert unreferenced or code-free
  stand-ins. They do not affect behaviour; the real declarations are unknown.
- **The CSM (SeaBIOS) blob**: no source (see the open request in README.md).
- **Library link order** for about ten modules: their code matches the image, but BaseTools orders their
  libraries differently from Google's build (notes/liborder-basetools-hypothesis.md). This affects byte
  identity, not behaviour.
