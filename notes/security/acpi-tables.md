# Host-supplied ACPI tables: measurement and the BadAML sideload concern

What this firmware does with host-supplied ACPI tables, established from the byte-exact reproduction,
and why "reproducible firmware" alone does not close the ACPI trust gap. This is an open-question /
analysis reference, not a memory-safety bug report.

Context: this reproduction exists to raise trust in GCE's Confidential VM (TDX) offering by rebuilding
its firmware from auditable source. A recurring question from reviewers is whether a verified firmware
*binary* is meaningful when the host can still inject behaviour through firmware-processed, host-supplied
data that the firmware does not bind into attestation. ACPI tables are the sharpest case.

## The concern (external, well-founded)

Host-supplied ACPI tables carry AML bytecode that the **guest kernel** interprets, and AML can perform
arbitrary physical-memory reads and writes — including into the guest's private, encrypted pages. This
is the "BadAML" class (ACM CCS 2025; previewed at Black Hat Europe 2024), which Edgeless Systems
reproduced end-to-end on bare-metal SEV-SNP: a malicious host that controls the ACPI tables controls
code that runs with kernel-level physical-memory access inside the TEE. The mitigation a verifier would
want is: the firmware measures exactly the ACPI tables it installs, and the platform owner publishes
*signed reference values* for them, so a verifier can tell a benign table set from a tampered one.

As it has been put: *a signed firmware binary that is benign on its own is of limited
value if the host can sideload an unsigned backdoor through ACPI on demand.* Open-sourcing and
reproducibly building the firmware does not, by itself, answer this — it must be paired with binding the
host-supplied configuration into attestation.

## What the reproduced firmware actually does (precise, source-grounded)

ACPI tables reach the guest over the QEMU FwCfg interface: the firmware reads `etc/table-loader` and the
referenced blobs and installs them in `OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpi.c`
(`InstallQemuFwCfgTables`, reproduced byte-for-byte). Contrary to the "ACPI arrives over an *unmeasured*
FwCfg interface" shorthand, this firmware **does measure** the FwCfg ACPI data:

- Each downloaded blob is measured as it is allocated — `QemuFwCfgAcpi.c:575`,
  `TpmMeasureAndLogData(1, EV_PLATFORM_CONFIG_FLAGS, EV_POSTCODE_INFO_ACPI_DATA, …, Blob->Base, Blob->Size)`.
- The `etc/table-loader` script itself is measured before processing — `QemuFwCfgAcpi.c:2139`, same
  event type/index.

PCR index 1 maps to **RTMR0** on TDX (`SecTpmMeasurementLibTdx.c`: `RTMR[0] => PCR[1,7]`), and the event
is recorded in the CCEL. So there *is* an RTMR0/CCEL record of the ACPI input.

The gap is more specific — and, for the BadAML concern, worse than "unmeasured":

1. **Measured pre-patch, installed-unmeasured.** The blob is measured at *download* (`:575`), then the
   loader **patches** it — GCE's `AddPciRoot`/`AddPciHoles` stages and the `pci-crs-whitelist` clamp
   rewrite the PCI `_CRS` windows and other fields (the `ProcessCmdAddPciRootStage1/2`,
   `ProcessCmdAddPciHoles`, `FilterPciCrsWhitelist` paths) — and the **installed** tables are never
   re-measured. The RTMR0 digest therefore reflects host-chosen *pre-patch* bytes, not the tables the
   guest kernel actually consumes.
2. **Some inputs not measured at all.** `etc/pci-crs-whitelist` is never measured; `MeasureHandoffTables`
   does not measure ACPI/SMBIOS content. (See `measurement-map.md`.)
3. **No signed reference values.** Google's Confidential-Computing endorsement signs the firmware *code*
   measurement (MRTD) and pins firmware identity; it publishes **no** golden RTMR0 ACPI digests and no
   signed ACPI reference set. So the RTMR0 ACPI entry exists in the log but is **unattestable**: a
   verifier has a host-chosen value with nothing authoritative to compare it against, and no way to
   recompute an "expected" value (that would require Google to publish both the golden tables and the
   firmware's patch transform).

Net: the host both chooses the ACPI content and supplies the (absent) reference, and the one measurement
that is taken is of the wrong (pre-patch) bytes. The practical consequence matches the concern — the
host can change the installed ACPI tables (and thus the AML the guest kernel executes) across reboots,
and attestation neither prevents it nor surfaces it to a relying party.

## Why this matters for the trust initiative

Reproducing the firmware from source establishes *which firmware code ran* (MRTD, now pinnable to a
from-source, hash-matched build). It does **not** establish *what host-supplied data that firmware then
installed for the kernel to execute*. ACPI/AML is the highest-impact instance (kernel-level arbitrary
physical R/W per BadAML), but it is one of a family of host-shaped, attestation-unbound inputs
(`pci-crs-whitelist`, the 64-bit MMIO aperture size, SMBIOS, the boot device/order; see
`measurement-map.md` and `SECURITY.md`). A fully trustworthy TDX boot would require binding the
installed ACPI tables (post-patch) into RTMR and publishing signed reference values — which is a
platform/endorsement change on Google's side, not a firmware-reproduction result.

This is analysis and an open question for Google's design, not a memory-safety defect in the reproduced
code: the firmware faithfully installs what the host sends, as designed. It is included because closing
it is necessary for the end-to-end trust story the reproduction is part of.

## Open questions (for a verifier or for Google)
- Is there any Google-side policy or endorsement field that pins or signs RTMR0 / the ACPI measurement?
  (None found in the public endorsement, which binds the firmware-code measurement only.)
- Would measuring the *installed* (post-patch) tables, plus a published golden set + patch transform,
  let a verifier validate the ACPI the kernel executes? (Yes in principle; requires Google-side action.)
- Does GCE's TDX configuration expose the TDVF/RTMR0 ACPI measurement to the attestation path at all, or
  is it discarded by the verifier for lack of reference values? (The latter, as far as the reproduction
  and the public endorsement show.)

## References
- BadAML — ACM CCS 2025; preview at Black Hat Europe 2024. Edgeless Systems' end-to-end SEV-SNP
  reproduction.
- `measurement-map.md` (this directory) — the full map of what is / isn't measured, and to which RTMR.
- `QemuFwCfgAcpi.c` (`InstallQemuFwCfgTables`, `ProcessCmdAllocate`) — the reproduced install/measure
  path; `InstallQemuFwCfgTables` is itself one of the assembly-lifted functions, shown byte-exact and
  functionally equivalent to the image in `assembly-equivalence.md`.
