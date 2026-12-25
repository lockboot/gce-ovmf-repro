# Notes: Google's GCE virtual UEFI firmware

Local working notes (not yet tracked; see the gitignore question). Findings from inspecting the
firmware binaries Google publishes for Confidential
VMs. The aim is to say, with evidence, what has to be trusted in Google's closed-source firmware,
and to separate what is proven from what is inferred.

Each claim is tagged: **[proven]** = read directly from the binary or a primary source; **[inferred]**
= follows from evidence but not confirmed; **[open]** = not yet checked.

## Why this matters

On GCP the UEFI firmware loads stage0, measures it, and decides Secure Boot. SNP, the SVSM and TDX
all attest *which firmware binary* ran, but none of them shows whether that firmware behaved. So the
firmware is in lockboot's trust base on GCP, and it is the one component whose source Google does not
publish. This file is the basis for any statement we make, internally or in a report, about what that
trust covers.

## What was examined

- Two firmware images from `gs://gce_tcb_integrity/ovmf_x64_csm/`:
  - `3cf4e1fe...fd` (SHA-384 name), the one our n2d SEV-SNP capture booted (2026-11).
  - `624ac419...fd`, the one our c3 TDX/Shielded capture booted.
- Tools, kept in `research/goog-edk2/tools/`: `fvscan.py` lists modules and build paths and diffs two images.
  The disassembly scripts used for the Secure Boot trace are in the session scratch dir, not kept (they
  are a one-off; re-derive from the binary if needed).

## Build provenance [proven]

- edk2, built with the CLANGDWARF toolchain in `DEBUG`. Every module keeps its debug build path, so a
  module maps to an edk2 source file.
- The embedded path is `/build/work/<hash>/google3/blaze-out/.../third_party/edk2/ovmf_x64_csm_debug_...`.
  So it is built from Google's internal `third_party/edk2` with Blaze, and the `<hash>` differs per build.
- `ovmf_x64_csm`: the `csm` is legacy BIOS support (`LegacyBiosDxe` is present).
- Both images carry the same 117 modules. The two differ in a few modules' bytes, not in the module list.
- `GSetup` reports a build date of 2025-01-10 09:00:00; GCE's Arm firmware prints the same. The date
  looks pinned, which removes timestamps as a reproducibility obstacle. [inferred]

## Modules not in upstream edk2 [proven]

A `GooglePkg` with three modules; all three GUIDs are present in both images. No source has been
found for any of them (a public `GooglePkg` exists elsewhere but does not contain these); the
cross-references below are a GUID in a boot log and a directory layout, not published code:

| Module | GUID | Role |
|---|---|---|
| `PvUefiPei` | `B1517C78-F518-42E5-B270-F4B1F402E53C` | Early-boot side of the `PvUefi` host interface |
| `PvUefiRuntimeDxe` | `4CF92BEA-7BC3-4537-AF26-16C5D6AC71BB` | UEFI variable service (get/set/enumerate/lock); stays resident after boot |
| `GSetup` | `40A7A3BE-1E67-4B86-92C4-72E3D32A207A` | Enrols PK/KEK/db/dbx **and the shim MOK lists `MokList`/`MokListX`** from `EFI/Google/GSetup` on the ESP, sets up `Boot####`/`BootOrder` (adds/deletes/overwrites, e.g. `Boot0064`), then reboots; exits if a PK is already set |

Cross-references:
- `PvUefiPei`'s GUID appears in an edk2 boot log posted to [edk2 PR 10891](https://github.com/tianocore/edk2/pull/10891#issuecomment-2752816525)
  (2025-03), from a contributor describing an "internal edk2 fork". The same log shows `Found SVSM vTPM`.
- `GSetup`'s directory layout matches ChromeOS's [vboot `install_gsetup_certs.sh`](https://github.com/Dasharo/vboot/blob/dasharo/scripts/image_signing/install_gsetup_certs.sh).

## The PvUefi host interface [proven]

`PvUefi` is a call-out from the firmware to the hypervisor, over port I/O and a shared-memory request
page (`PvUefiPortIOCall`, `PvUefiRead`/`Write`, a `PVUEFI_REQUEST_V1` in a page bounded by
`PcdOvmfPvUefiSharedMemSize`). `PVUEFI_CALL` call sites are not confined to `GooglePkg`; they are also in
standard modules: `DxeCore`, `BdsDxe`, `PlatformPei`, `PlatformDxe`, `AmdSevDxe`, `Tcg2Pei`, `Tcg2Dxe`,
`SecurityStubDxe`, `UiApp`. So the standard edk2 modules are patched, not merely recompiled.

Two uses identified:
- **UEFI variables** go through `PvUefiRuntimeDxe` to the host (`PvUefiGetVariable`, `PvUefiSetVariable`,
  `PvUefiGetNextVariableName`, `PvUefiQueryVariableInfo`, `PvUefiRegisterLockedVariable`).
- **Secure Boot signature checks** go through the host, see below.

## Secure Boot is decided by the host [proven]

In `SecurityStubDxe` (which holds edk2's `DxeImageVerificationLib`), the image-verification path calls a
`PvUefiAuthenticodeVerify` wrapper. Traced in the n2d SNP image (`SecurityStubDxe` at its FFS offset):

- `DxeImageVerificationLib` (the PCR-measuring verifier) calls `PvUefiAuthenticodeVerify`, which marshals
  the image and signature into the `PVUEFI_REQUEST_V1` page (call code 6) and invokes `PvUefiCall` ->
  `PvUefiPortIOCall`. The accept/reject result is read back from the shared page. There is no in-guest
  RSA/PKCS#7 verification on this path; `PvUefiPkcs7GetSigners` and `PvUefiX509GetTbsCert` are also host
  calls.
- Supporting evidence: scanning `SecurityStubDxe` for crypto constants finds SHA-256/SHA-512 round
  constants (used for the *measurement* hash) but no RSA OIDs or PKCS#7 `signedData` verification material
  beyond ASN.1 scaffolding. The signature maths is not in the guest module.
- The same wrapper and call site are present in the c3 TDX image.

**Vendor-confirmed.** A Google engineer (deeglaze) states in `gce-tcb-verifier` issue #38 (2024-08):
"Authenticode PKCS#7 verification logic is currently delegated to the host." This independently
corroborates the disassembly finding below.

**Consequence.** On GCE, "is this image's signature valid?" is answered by the hypervisor, and the
Secure Boot variables (PK/KEK/db/dbx) are served by the hypervisor too. Under SEV-SNP/TDX the guest
memory is encrypted, but these calls cross out to the host by design, so a host that wants to can accept
an image the db would reject, or serve a db of its choosing.

What this does **not** change:
- stage0's hash is still extended into the vTPM (a measurement, computed in-guest, not a host call), so
  the attestation chain's record of *what ran* is intact.
- It does weaken stage0's own `require_secure_boot_enforcing()` gate on GCE: the state it reads
  (`SecureBoot`, `SetupMode`, `AuditMode`) comes from host-served variables. [inferred] Worth a note in
  stage0 rather than a code change: the gate is still correct on EC2, where the varstore is also
  host-side but there is no SNP/TDX claim riding on it.

## Measurement is computed in-guest [proven]

The question that matters for the root of trust is not whether the firmware *gates* what loads (it
delegates that, above) but whether it *measures what it actually loaded*. From the binaries:

- The SHA-256 transform is in-guest: `SecurityStubDxe` and `Tcg2Dxe` both contain the full 64-word
  round-constant table; `DxeCore` does not. The image hash is computed inside the VM over the image
  being loaded.
- The extend is in-guest TPM code: `Tcg2Dxe` carries `HashLogExtendEvent` and ~28 `Tpm2*` routines, and
  `TdTcg2Dxe` the RTMR equivalent; `SecurityStubDxe` links the measure-boot library.
- The `PvUefi` (host) call sites in `SecurityStubDxe` are confined to the Secure Boot verdict
  (`PvUefiAuthenticodeVerify`, `Pkcs7GetSigners`, `X509GetTbsCert`). The digest is never fetched from
  the host.

So the firmware records a locally computed hash of the bytes it loads. A host that substitutes the image
changes the measurement (fail-closed at the verifier); it cannot record one digest while running a
different image *without altering the measurement code itself*.

**Residual, and it is narrow.** "Without altering the measurement code" is what a string/strings pass
cannot settle, because `Tcg2Dxe` and `SecurityStubDxe` are patched (they carry `PvUefiCall` sites). Those
sites are the Secure Boot path, confirmed; whether the hashing or extend logic was changed elsewhere in
those two modules is what the reproduce-and-diff pass must check. This scopes the core root-of-trust
question to two modules.

Nuance by platform: the hash is computed in-guest everywhere, but the register it is extended into is
host-managed on a plain SNP/Shielded VM, inside the guest on an SVSM VM, and in the CPU (RTMR) on TDX.

## The SVSM does not move Secure Boot in-guest [proven]

The published SVSM `.igvm` images embed the same firmware: they contain `SecurityStubDxe` with
`PvUefiAuthenticodeVerify` and the same count of `PvUefiCall` sites as the bare `.fd`. So an SVSM VM gets
an in-guest vTPM for the *measurements*, but the Secure Boot signature check and the UEFI variables still
go to the host. The SVSM changes where measurements are kept, not who decides Secure Boot.

## Could Google run unmeasured code in the guest?

The underlying trust question. Two distinct ways code could enter, with different answers.

**Unmeasured code in the firmware: no path found.**

- The launch measurement covers the **whole firmware binary**: `sev-snp-measure` feeds the entire `.fd`
  as measured pages (`update_normal_pages(ovmf.gpa, ovmf.data)`). Nothing in the firmware is outside it.
- **No SMM.** The images carry no `Smm*` modules, so there is no system-management code beneath the
  measured firmware. The `PvUefi` host-call design exists in place of in-guest SMM privilege separation.
- The only unmeasured pages in the SNP launch are reserved scratch (`SNP_SEC_MEM` via
  `update_unmeasured_pages`) and the secrets/CPUID data pages. These are data, not firmware code, and the
  measured firmware controls whether it ever executes them.

So everything executing inside the encrypted guest is in the measured, published firmware binary.

**How stage0 itself is loaded and measured.** stage0 is `BOOTX64.EFI` on the boot disk's ESP (host
storage), selected by the `BootOrder`/`Boot0001` variables (host-served via `PvUefiRuntimeDxe`). It is
trusted by measurement, not by origin: the loader `DxeCore` routes `LoadImage` through the Security2
arch protocol, which `SecurityStubDxe` implements as the Secure Boot verdict (host call) plus the
measurement, an in-guest hash extended by `Tcg2Dxe`/`TdTcg2Dxe` into PCR4 (PCR2/RTMR1 on TDX). The boot
variables that chose it are themselves measured (PCR1). A swapped disk or boot entry yields a different
measurement -> fail-closed at the verifier.

Chain of measuring agents: CPU measures firmware (MRTD / launch measurement) -> firmware measures stage0
(PCR4/2 or RTMR1) -> stage0 measures stage1 (PCR14) -> up the chain. Everything from stage0 up is
lockboot's own code; the firmware is measured by the CPU. The one link performed by code we cannot yet
audit is **firmware -> stage0**.

**Residual 1: measured but opaque.** Measurement stops a third party and silent drift, not Google:
Google signs the endorsement for whatever measurement its firmware produces, so a modified firmware
yields a different-but-still-endorsed measurement. The only lever against Google-as-author is that the
binary is published -> the reproduce-and-diff, scoped to the measurement modules (`Tcg2Dxe`,
`SecurityStubDxe`, `TdTcg2Dxe`). Caveat: Google could serve one VM a special endorsed build; pinning the
exact measurements we accept narrows this but still trusts Google not to sign a backdoor for us.

**Residual 2: the host-side `PvUefi` backend.** Genuinely unmeasured and unpublished, but it runs on the
host, outside the SNP/TDX boundary: it cannot execute in the guest or read guest memory. It reaches the
guest only through returned data (Secure Boot verdict, variable values), which our model already distrusts.

**The check that would break residual 1 open:** a `PvUefi` call that returns executable code or a jump
target (rather than data) would let host code run inside the measured firmware's context, unmeasured.
Seen so far: `PvUefi` carries variables and the Secure Boot verdict, both data. Not every call site has
been checked. [open] Ruling this out is the sharp version of the firmware audit.

## Where this leaves the "no source" question

- The firmware is a patched edk2, not a from-scratch blob, and it is a debug build, so a module-by-module
  comparison against upstream is feasible. See the reproducibility research item in `TODO-TDX-SNP.md`.
- The sensitive logic (variable storage, Secure Boot verification) is deliberately *not* in the guest; it
  is in the hypervisor, which no published binary or source covers. So even a perfect reproduction of the
  firmware binary would not let us audit the Secure Boot decision: that code is not in it.
- For certification purposes, the honest statement is: on GCE the root of trust is the hypervisor for
  Secure Boot and variables, and a fixed, inspectable (not yet reproduced) firmware binary for everything
  measured into the vTPM/RTMRs. The SVSM and TDX move the *measurement* into hardware-signed registers;
  they do not move the Secure Boot decision out of the host.

## Threat model: a non-measuring load ("magic module")

The concern under TDX (root of trust = the CPU, which measures the firmware via MRTD): does the firmware
contain logic that, on some host-controllable signal, loads and executes code it does **not** extend into
an RTMR, then resumes the normal measured path? That would let the host run code in the guest TEE with a
clean quote.

**Why attestation cannot catch this.** A load that skips the extend is invisible by construction: the
quote, the RTMRs and the event log all look exactly as expected, because the step that would record the
load is the step being skipped. So booting, quoting and replaying cannot exclude it. Only static analysis
of the firmware, or a trusted rebuild and diff, can. This is the core argument for why source
availability (not just a signed binary) should be a certification requirement.

**Where such logic would have to live** (finite set of chokepoints; all four modules are patched):

| Chokepoint | Damning finding | Verify |
|---|---|---|
| `DxeCore` load/dispatch | input-gated branch that skips the Security2 measure hook, or a map-and-jump bypassing the dispatcher | the hook runs unconditionally for every image; no alternate execute path |
| `SecurityStubDxe` measure hook | "if flag, extend the expected hash not the real one" | always hashes the real image and extends |
| `TdTcg2Dxe` extend | extends a fixed or host-supplied value | digest computed from real event data; log matches |
| `PvUefi` handlers | a call returning a buffer later executed or `LoadImage`'d unmeasured | every return consumed as data only (finite call-site set) |
| `fw_cfg` path (`QemuKernelLoaderFsDxe`, `LinuxInitrdDynamicShellCommand`, `QemuFwCfgAcpiPlatform`; 192 `fw_cfg` refs) | loads host-supplied code without measuring | inert on GCE, or it measures what it loads |

**Evidence standard for a public report.** Show the control flow: host-controllable input X -> load of
region Y -> Y executed -> Y never extended into any RTMR -> normal path resumes, with the disassembled
branch and the source of X. The bar is the branch, not its absence; a benign unmeasured-*data* path is
not a backdoor, and a false accusation is costly.

**Checkable now (binaries only, no VM, no rebuild):** a blatant input-gated load-without-measure is an
anomalous branch in the four modules and the `PvUefi` call sites, findable by disassembly. The rebuild
makes it rigorous (any extra branch stands out against upstream), but reproducibility is best-effort, so
compare logic, not bytes.

**Honest limit.** Static analysis can find a backdoor but cannot prove its absence against a determined
obfuscator. The defensible claim is either "found X, here is the branch" or "audited every
load/measure/extend chokepoint in `DxeCore`, `SecurityStubDxe`, `Tcg2Dxe`/`TdTcg2Dxe` and the N `PvUefi`
sites; all route through measurement; diff against upstream commit C attached." Evidence of absence at the
chokepoints, not a universal proof.

## Static audit (Binary Ninja HLIL, TDX image) — first pass

Decompiled HLIL of six modules from the TDX image (`research/goog-edk2/modules/tdx/*.txt`), navigated
with `research/goog-edk2/tools/hlil.py`. Goal: find any non-measuring / "magic module" load path. **None found so
far** across the measured-load chain. Details:

- **`DxeCore` load path** (`CoreLoadImageCommon` = `sub_41238f`; PE loader = `sub_411ada`). Every image
  load calls `gSecurity2->FileAuthentication` unconditionally when the protocol is present (it is), and
  bails on a negative result (fail-closed). The PE loader/relocator is reached only from here, only after
  that call — no second loader bypassing it. The one host call on the path is `PvUefiLogModuleLoadEvent`:
  one-way telemetry of the module name; its return feeds only a debug print. [proven, HLIL]
- **`SecurityStubDxe` measure handler** (`Tcg2MeasurePeImage` = `sub_41409f`). Builds the event and calls
  the Cc protocol's `HashLogExtendEvent` (and the Tcg2 one) with flag `0x10` = PE_COFF_IMAGE, so the
  protocol hashes the actual loaded image at `(ImageAddress, ImageSize)` and extends. No branch keyed on
  image identity, name or a host flag skips the extend. The only skips are: no measurement protocol present
  (returns an error, not silent success) and the stock PE-subsystem-range check (upstream behaviour). [proven, HLIL]
- **`TdTcg2Dxe` RTMR extend** (`TdHashLogExtendEvent` = `sub_4093da` -> `TdExtendRtmr` = `sub_40094a`).
  The digest is computed in-guest (SHA-384) over the supplied image/event, then `TdExtendRtmr` issues the
  real `TDG.MR.RTMR.EXTEND` TDCALL (leaf 2) extending `RTMR[MrIndex]` with that digest. Rejects MRTD
  (index 0) and out-of-range indices. No path extends a fixed or host-supplied value, and none returns
  success without extending. [proven, HLIL]
- Secure Boot verdict is host-delegated (established earlier); that is an authorization question, not a
  measurement-integrity one, and does not affect the digests above.

So on the evidence read so far, the firmware routes every DXE image load through the measure hook and
extends the real, in-guest-computed hash of the bytes it loads, with no identity- or host-gated bypass.

Residual checks — all resolved in this pass (static, no rebuild):

- **Dispatcher** [proven, HLIL]: the measure handler `sub_4144d9` is registered via
  `RegisterSecurity2Handler` (`sub_411ab9`) with mask `0x80000004` (MEASURE_IMAGE | IMAGE_REQUIRED); the
  verify handler `sub_413074` with `0x80000001` (VERIFY | IMAGE_REQUIRED) — both stock. The Security2
  `FileAuthentication` entry (`sub_41496c`) calls `ExecuteSecurity2Handlers` (`sub_411beb`) with op `0xf`
  (VERIFY|DEFER|MEASURE|CONNECT_POLICY), so every buffer image load runs the measure handler, in the same
  pass as verify. A verify failure aborts the load (fail-closed), so there is no loaded-but-unmeasured image.
- **`PvUefi` call sites** [proven, HLIL]: `PvUefiRuntimeDxe` exposes only the variable service
  (Get/Set/GetNext/QueryInfo/SetMode/RegisterLocked), returning variable data to caller buffers; its only
  indirect calls are through the standard `gBS`/`gRT` tables. `PvUefiPei` does early setup, no load/execute.
  No `PvUefi` result is used as a call target or passed to `LoadImage`.
- **`QemuKernelLoaderFsDxe`** [proven, HLIL]: the `fw_cfg` interface plus a SimpleFileSystem; it never
  `LoadImage`/`StartImage`s itself, so anything from `fw_cfg` is loaded through the measured
  `CoreLoadImageCommon`. Not an unmeasured-execution path.
- **PE hasher `sub_40a723`** [proven, HLIL]: stock Authenticode-style SHA-384 over the real image ranges
  (parses the PE header, excludes checksum + certificate directory), using the in-guest `HashLibTdx`. Not a
  constant or truncated range.

**First-pass conclusion.** Across the entire TDX measured-load chain — `DxeCore` load routing,
`SecurityStubDxe` dispatcher + verify + measure handlers, `Tcg2MeasurePeImage`, and the `TdTcg2Dxe`
RTMR extend — no non-measuring / "magic module" path was found in the decompiled HLIL. Every image load
is routed through `FileAuthentication`, which runs the measure handler, which hashes the real loaded image
in-guest and extends the digest into the RTMR via a genuine TDCALL, with no branch keyed on image identity
or host input that skips it. The host interface (`PvUefi`) carries data only (variables, Secure Boot
verdict, load telemetry), never code.

This is evidence of absence **at the audited chokepoints**, from the decompiler. It does not rule out a
subtlety the decompiler mis-rendered, or altered logic elsewhere in the measurement modules; those are what
the reproduce-and-diff pass (below) is for. But the "could Google load an unmeasured module" hypothesis is
not supported by the code as read.

### Second pass: PEI phase and FV dispatch

The first pass covered the DXE `LoadImage` path (applications such as stage0). The firmware's own drivers
do not use `LoadImage`; they are dispatched from firmware volumes and are trusted by being in the measured
image. `DxeCore` has **zero** measurement calls, confirming FV drivers are not measured per-driver. So the
question moves to PEI: are the dispatched FVs measured, and can a volume enter unmeasured?

Traced in `Tcg2Pei`, `PeiCore`, `PlatformPei` (HLIL) plus GUID checks on the `.efi`:

- **FV measurement** (`Tcg2Pei` `MeasureFvImage` = `sub_8d0e89`): for each FV HOB it either extends a
  `PrehashedFvPpi` digest (if one covers all active banks) or hashes the real FV in-guest and extends
  (`sub_8d0477`: flag 0 = hash the data, flag 1 = extend a supplied digest).
- **No prehash producer** [proven]: the `PrehashedFvPpi` string/GUID appears only in `Tcg2Pei` (the
  consumer); no module installs it. So the prehash (digest-substitution) branch is never taken — FVs are
  hashed for real.
- **No measurement exclusion** [proven]: the `gEfiFirmwareVolumeInfoMeasurementExcludedPpiGuid`
  (`6E056FF9-...-EAAE`) appears only in `Tcg2Pei` (which locates it); **no module installs it**, so the
  exclusion list is empty and no FV is exempted from measurement.
- **Dispatched = measured** [proven]: the FV-info PPI (`gEfiPeiFirmwareVolumeInfo2PpiGuid`) is installed by
  `PlatformPei` and consumed by both `PeiCore` (dispatch) and `Tcg2Pei` (measure), so the volumes that get
  dispatched are the volumes that get measured.
- **No host-sourced dispatchable FV** [proven, by absence]: `PlatformPei` builds no FV HOB from `fw_cfg`
  (its `fw_cfg` use is hardware/memory/PCI/fdt config); the DXE FV it publishes is at the fixed firmware
  address. `DxeCore` reads no `fw_cfg`; it dispatches from HOB-listed FVs and encapsulated FV images only.

**Overall conclusion (static, TDX).** Across SEC-handoff -> PEI dispatch -> DXE dispatch -> DXE
`LoadImage`, every path by which code comes to execute in the guest is measured: FV-resident drivers via
the PEI FV measurement (real in-guest hash, nothing excluded, nothing prehash-substituted), and loaded
applications via the DXE measure hook, extended into the RTMRs by genuine TDCALLs. No branch keyed on image
identity or host input skips a measurement, and the `PvUefi` host interface carries only data. The "could
Google run unmeasured code in the guest" hypothesis is not supported anywhere in the decompiled boot chain.

**What this is and is not.** It is evidence of absence across the audited boot chain, from one decompiler's
output. It does not cover: the SEC/CRTM reset path (`SecMain`, covered by MRTD but not line-traced here),
anything the decompiler mis-rendered, or logic altered within a module in a way that reads as benign. Those
are what the reproduce-and-diff pass settles, and that is the remaining work.

## Prior public work on GCE firmware

Checked for existing audits before treating our static analysis as novel. Summary: the public state of
the art reproduces the measurement *value* and concludes the firmware is not independently auditable; no
one has publicly reverse-engineered its measurement/load path. Our disassembly-level audit (above) appears
to be new.

- **CENSUS, "Challenging the Boundaries of Confidential Computing"** (PUBLIC report, ~31pp, GCP TDX C3 +
  NVIDIA H100; shared with Google & Intel). Reproduced the **MRTD** via Google's `gce-tcb-verifier`, noted
  RTMR0 harder to reproduce and RTMR2/3 zeroed "in configurations that directly boot a UKI and do not use
  intermediate bootloaders such as GRUB" (relevant to lockboot). Concluded the firmware "source remains
  partially opaque" and flagged "opaque firmware trust anchors that cannot be independently verified." It
  did **not** disassemble the firmware or analyse the load/measure path. https://census-labs.com/documents/challenging_the_boundaries_of_cc.pdf
- **fnerdman (Ritual), Ethereum Research, 2026-05.** "The firmware is inspectable but not independently
  auditable. You can see the binary. You cannot verify what it does without reverse engineering it."
  States the reproducible-build effort "went nowhere" (proprietary toolchain diverging from upstream edk2).
  Frames RE as the thing still needed, i.e. not yet done publicly. https://ethresear.ch/t/physical-integrity-attestation-and-the-state-of-permissionless-tees/24964
- **Dionna Glaze (Google) + `gce-tcb-verifier`** issue/forum comments: vendor-side statements on
  non-reproducibility and shelved transparency plans. Not an independent audit.
- **General CVM-firmware research** (SIGMETRICS '25 empirical CVE study): ~54% of SEV-SNP/TDX CVEs are in
  firmware. Context, not GCE-specific.

So: reproducing the measurement value is done and corroborated; auditing the firmware's behaviour is not.
That gap is what the HLIL audit above and the reproduce-and-diff below fill.

## Adjacent vector: host-supplied ACPI / AML (BadAML) — likely the real exposure

This sits BESIDE the firmware load path we audited clean, and is a more concrete unmeasured host->guest
code path. The guest kernel interprets ACPI AML bytecode supplied by the host; if that bytecode is not
measured, a malicious host can swap it and run code inside the CVM.

Confirmed:

- **BadAML** (ACM CCS 2025; Edgeless Contrast CVE-2026-100839, High 8.4). Host swaps unmeasured ACPI
  tables; crafted AML runs in the guest kernel's ACPICA interpreter, reaching private guest memory ->
  arbitrary code execution in the CVM.
- **Platform split (stock OVMF):** affects **SEV-SNP** (ACPI not measured) but **not TDX**, "because OVMF
  measures ACPI tables into RTMR0 on Intel TDX." Contrast v1.18.0 also sandboxes the AML interpreter from
  private pages.
- **GCE specifically (vendor statements, `gce-tcb-verifier` issues #38/#73, deeglaze 2024-2025):** ACPI
  reaches the guest via the **unmeasured FwCfg interface**; "The PCClient Platform Firmware Profile does
  not actually measure the content of the ACPI tables"; `EV_POST_CODE` is "not measured to PCR0 because
  Google wants to reserve the right to change the firmware and ACPI tables across reboots"; signed ACPI
  references "should" be published, not stated to be. Google's engineer explicitly calls the unmeasured
  AML "an attack vector ... unmeasured (untrusted) code in the trusted environment."
- **Kernel mitigation is nascent:** a 2026-04 patch "ACPI: block AML access to confidential VM private
  memory" (`drivers/acpi/cvm_guard.c` + ACPICA `exregion.c` hook) exists, motivated by BadAML, **not
  confirmed merged**. `lockdown=confidentiality` blocks `custom_method`/configfs table loading, NOT
  host firmware-provided AML.

Why this matters for lockboot: it bypasses the entire measured-boot chain, because it is the OS
interpreting host AML, not firmware loading code. The firmware audit being clean does not help here.

Open (the decisive ones):

**Does GCE's TDX firmware measure ACPI into RTMR0? Static evidence says no.** [proven, HLIL+strings]
Checked every place a measurement could occur:
- The ACPI installers `QemuFwCfgAcpiPlatform` and `AcpiTableDxe` contain **no measurement code at all** —
  no `HashLogExtend`, `Measure`, `TpmMeasure`, `Tcg`/`Pcr`/`Rtmr` strings (these are DEBUG builds, where a
  measure call carries debug strings).
- `TdxDxe` actively installs/alters ACPI tables (`TdxAcpiTable.c`, `AlterAcpiTable`, via the ACPI SDT/Table
  protocols) but **does not measure** them.
- No TPM/CC module (`Tcg2Pei`, `Tcg2Dxe`, `TdTcg2Dxe`) references ACPI; their RTMR extends are driven by FV
  measurement, PE image loads, GPT, variables and separators — never ACPI.
So GCE's TDX firmware appears **not** to measure the host-supplied ACPI tables into RTMR0, unlike stock
TDVF (whose ACPI-into-RTMR0 measurement is what makes stock TDX immune to BadAML per Edgeless). That is
consistent with Google's own "EV_POST_CODE/ACPI deliberately not measured" statement. **Implication:
lockboot on GCP TDX is exposed to the BadAML class like SNP, not immune like stock TDX.**
      Still worth a live RTMR0 dump to confirm beyond the static read, and reading QemuFwCfgAcpiPlatform's
      HLIL (only string-scanned so far, not decompiled).
- [ ] Does lockboot's pinned Fedora kernel carry any AML/opregion CoCo guard? (Almost certainly not.)
- [ ] On GCP **SNP**, ACPI is unmeasured regardless — lockboot there is exposed unless the kernel guards AML.
- [ ] Record this in `TODO-TDX-SNP.md` as an attestation-coverage gap and a real risk, not just a firmware note.

## Reproduce-and-diff plan

Goal: either rebuild each module from public edk2 source, or list exactly what differs, so the trust
statement rests on inspection rather than on Google's word. It will not cover the hypervisor-side logic
(variables, Secure Boot verify), which is in no published artifact.

Groundwork done (above): build toolchain and tree, the module list, the non-upstream `GooglePkg`, and
the host-delegated Secure Boot path (the "first, disassemble `SecurityStubDxe`" step is done; it is
delegated to the host).

Remaining:

- [ ] Base commit: Google (issue #38, 2024-08) says the fork is on **`edk2-stable202302`** with patches.
      Our 2026 binaries also carry `AmdSvsmLib` / `Found SVSM vTPM` (added upstream later), so they are
      either a newer stable tag or 202302 + backports — confirm against the binary before building.
- [ ] Build that commit with CLANGDWARF `DEBUG` and the same package set, then compare module by module.
      Sort modules into identical / differ only in build path or timestamp / changed. The embedded build
      path carries a per-build hash, so expect path-only differences everywhere; compare on code, not bytes.
- [ ] Review the changed modules in trust order: the loader and measurement path first (`DxeCore` =
      owns LoadImage; `SecurityStubDxe` = measure + Secure Boot hook; `Tcg2Dxe`/`TdTcg2Dxe` = hash and
      PCR/RTMR extend), then `PvUefi*`, then resident-after-boot (`*RuntimeDxe`).
- [ ] Diff consecutive releases to see how much Google changes at a time. The bucket holds 47 `.fd`
      images from 2024-05 to 2026-12.

Done when every module is either reproduced from public source or listed with what differs.

## Open items

- [ ] Confirm the `PvUefi` variable path has no in-guest authentication of db/dbx updates either.
- [ ] Read `PvUefiPei` to see what it sets up before DXE (it loads right after `CpuMpPei`).
- [ ] Check every `PVUEFI_CALL` site: confirm none returns executable code or a control-flow target
      (data only). This is the "unmeasured code in the guest" question.
- [ ] `DxeCore`: confirm `CoreLoadImage`/dispatch invokes the Security2 measure hook for every image with
      no input-gated skip, and no map-and-jump that bypasses it.
- [ ] `TdTcg2Dxe`: confirm the RTMR extend uses the computed hash of the real event, never a fixed or
      host-supplied value.
- [ ] `fw_cfg` load path: confirm it is inert on GCE, or that it measures what it loads.
- [ ] Check whether the SVSM firmware image (the `.igvm` builds) makes the same host calls, or whether the
      SVSM changes the Secure Boot / variable trust.
- [ ] Note in stage0: on GCE the Secure Boot enforcing gate rests on host-served variables.
