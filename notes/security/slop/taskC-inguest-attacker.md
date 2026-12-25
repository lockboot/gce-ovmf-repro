# TASK C - in-guest attacker: can the OS forge/replay/suppress firmware measurements?

For lane2 / the user. Uncommitted (gitignored notes/security/). Threat actor: a party controlling
the guest OS, bootloader, disk and boot variables, and able to issue TDCALLs incl.
TDG.MR.RTMR.EXTEND. Question: can it break integrity of the measurements the FIRMWARE establishes,
for a verifier? Source-first; TDX-module behaviour (not in firmware source) marked **[spec]**.

Bottom line: **No forge, no suppress of the firmware's established measurements.** MRTD is immutable;
the RTMR/PCR firmware prefix is append-only with no guest reset. The attacker CAN *append* further
extends to any RTMR (including RTMR0/1) after the firmware's last measurement and after EBS - so a
verifier must replay the full CCEL to the RTMR value (not check event presence) and must treat any
state past the firmware's ExitBootServices extend as attacker-influenced. measure==execute holds
(no TOCTOU). No firmware measurement service survives EBS; no functional firmware-write path.

================================================================================================
## C1 - RTMR / MR extension authority

**MRTD (MR index 0): immutable post-launch - VERIFIED (source) + [spec].**
- Firmware service refuses it: `TdHashLogExtendEvent` returns EFI_INVALID_PARAMETER with "MRTD
  cannot be extended in TDVF" (`SecurityPkg/Tcg/TdTcg2Dxe/TdTcg2Dxe.c:1358-1361`); PCR0 maps to
  MRTD (`MapPcrToMrIndex:966`).
- Guest direct path cannot target it: `TdExtendRtmr` (`MdePkg/Library/TdxLib/Rtmr.c:40-90`) only
  accepts `Index < RTMR_COUNT` (=4, i.e. RTMR0-3) and issues `TdCall(TDCALL_TDEXTENDRTMR, buf,
  Index,...)`. TDG.MR.RTMR.EXTEND architecturally extends only RTMR0-3, never MRTD [spec].
- => the firmware-code identity in MRTD cannot be altered by anyone at runtime.

**RTMR0-3: not firmware-exclusive - the TDX module does not gate the caller [spec].**
- Firmware uses the CC Measurement protocol mapping PCR1/7->RTMR0, PCR2-6->RTMR1, PCR8-15->RTMR2
  (`MapPcrToMrIndex:954-977`) and makes its measurements there through to ExitBootServices
  (OnExitBootServices, `:2224-2243`, the firmware's LAST extend).
- The direct guest primitive `TdExtendRtmr`/TDG.MR.RTMR.EXTEND accepts any Index 0-3 (source:
  Rtmr.c above) and goes straight to the TDX module. **The TDX module imposes no caller privilege
  on TDG.MR.RTMR.EXTEND [spec]: any TD software - firmware OR the OS - can extend any RTMR0-3.** So
  "RTMR0/1 are firmware-only" is a convention, not an enforced property.
- BUT extension is append-only: RTMR_new = SHA384(RTMR_old || data); RTMRs reset only at TD build,
  never by the guest [spec]. Therefore, against the firmware's established RTMR0-2 prefix the
  in-guest attacker can:
  - FORGE a firmware measurement to a chosen value: **NO** (pre-image resistance; no guest reset).
  - SUPPRESS/remove an already-extended firmware measurement: **NO** (append-only).
  - APPEND arbitrary extends to any RTMR0-3 after the firmware is done, incl. post-EBS: **YES**.
    This changes the final RTMR; a verifier doing full CCEL->RTMR replay sees the extra/unexpected
    events (mismatch). Only a verifier that checks "event X is present" rather than replaying the
    whole log to the register could be fooled into accepting attacker-appended state.

**C1 verdict:** firmware measurement prefix is unforgeable and unsuppressable; the residual is
append-after, which full-log replay catches. Verifier rule: replay the entire CCEL into RTMR0-2 and
reject if it does not reproduce the quoted register; do not trust event-presence; treat any extend
after the firmware's EBS event as untrusted.

================================================================================================
## C2 - does any firmware measurement/log service survive ExitBootServices?

**No firmware measurement SERVICE is OS-callable post-EBS - VERIFIED (source).**
- The CC Measurement protocol is installed by TdTcg2Dxe, `MODULE_TYPE = DXE_DRIVER` (boot-time), via
  `gBS->InstallMultipleProtocolInterfaces (..., &gEfiCcMeasurementProtocolGuid, ...)`
  (`TdTcg2Dxe.c:2401-2403`) - a boot-services protocol.
- The Tcg2 (vTPM) protocol is installed by Tcg2Dxe, also `MODULE_TYPE = DXE_DRIVER` (boot-time).
- The only DXE_RUNTIME_DRIVER-adjacent item in SecurityPkg is AuthVariableLib (a library, not a
  measurement service). No runtime measurement driver exists.
- Both drivers' code lives in boot-services memory and their protocols leave the handle database
  unusable to the OS once boot services end. So after EBS the OS cannot invoke the firmware's
  HashLogExtendEvent / MeasurePeImage services. The firmware's final RTMR extend is the EBS event
  (`:2224-2243`).

**What remains (not a firmware primitive):** the OS can still extend RTMRs directly via
TDG.MR.RTMR.EXTEND and vTPM PCRs via the TPM MMIO interface - the standard TDX/TPM post-EBS model,
append-only (C1). That is the OS using its own interfaces, not a firmware-mediated append.

**Event log:** the CCEL / TCG2 log is a handoff memory structure; after EBS the firmware does not
append to it. If it sits in OS-accessible memory the OS could rewrite the log bytes, but that
desynchronizes the log from the RTMR and fails replay (C1). [The exact memory type of the CCEL/log
region - EfiReserved vs OS-reclaimable - I did not trace this pass; flag if you want the
log-tamper-vs-replay angle firmed, though it does not change the forge/suppress conclusion.]

**C2 verdict:** no post-EBS firmware append/forge primitive. Append-only OS extends are expected and
caught by replay.

================================================================================================
## C3 - measure == execute (TOCTOU) on user-controlled boot inputs

**Normal LoadImage path: measured bytes are byte-identical to executed bytes - VERIFIED (source).**
`MdeModulePkg/Core/Dxe/Image/Image.c` CoreLoadImageCommon reads the file **once**: `FHand.Source =
SourceBuffer` if the caller supplied one (`:1202-1204`), else `FHand.Source =
GetFileBufferByFilePath(...)` (`:1250-1256`). That same `FHand.Source` is passed to
`gSecurity2->FileAuthentication(..., FHand.Source, FHand.SourceSize, ...)` (`:1274-1282`) AND to
`CoreLoadPeImage(BootPolicy, &FHand, ...)` / `PeCoffLoaderLoadImage` (`:1384`, `:575-743`), then
freed (`:1468`). The measure handler `DxeTpm2MeasureBootHandler` measures the **passed** FileBuffer
(`SecurityPkg/Library/DxeTpm2MeasureBootLib/DxeTpm2MeasureBootLib.c:794-857`,
`Tcg2MeasurePeImage(FileBuffer, FileSize, ...)`) and, if `FileBuffer == NULL`, returns
`EFI_SECURITY_VIOLATION` (`:789-792`) - it **never re-reads** the file. Single read, one buffer,
measured and executed. No second read between measure and execute => no TOCTOU.

**G38 shim-fallback path (FallbackEmulationLib): measure==execute holds; the weakness is admission,
not TOCTOU.** The size + first-4000-byte comparison (CompareCsvTargetToBootLoader) is a SEPARATE,
earlier admission check that decides whether to add the Boot#### option; it is NOT the measurement.
The option is then booted through the same LoadImage path above, so the firmware measures the
actually-loaded image. A disk swap between the G38 compare and the boot changes WHICH image loads,
but the measurement reflects the swapped image that actually executes - so there is no measurement
forgery. The only weakness is the weak admission gate (size + 4000 bytes), already filed as G38.

**C3 verdict:** on both paths the firmware measures exactly what it executes. The G38 concern is
"which image is chosen" (host/disk-controlled, G38), not "measure one, run another".

================================================================================================
## C4 (secondary) - guest-reachable firmware-write / capsule / FMP

**No functional firmware-update path - VERIFIED (source).**
- `CapsuleLib` is the null implementation: `OvmfPkgX64.dsc:192`
  `CapsuleLib|MdeModulePkg/Library/DxeCapsuleLibNull/DxeCapsuleLibNull.inf`.
- `UpdateCapsule` (`CapsuleRuntimeDxe/CapsuleService.c:125-127`) calls `SupportCapsuleImage`, which
  the null lib returns `EFI_UNSUPPORTED` for (`DxeCapsuleLibNull.c:23-27`), and returns that - so no
  capsule is processed; `ProcessCapsuleImage` is likewise null (`:42-46`).
- No FmpDxe / EsrtDxe / EsrtFmpDxe in the build (OvmfPkgX64.dsc/.fdf).
- On a TD the BFV (code, the region MRTD pins) is firmware-private and not writable by the OS, and
  MRTD is fixed at TD build. So the in-guest attacker cannot alter what MRTD measures.

================================================================================================
## Verified vs observed / spec
- **Source-verified (this tree):** MRTD extend reject (TdTcg2Dxe.c:1358); PCR->MR map (:954-977);
  TdExtendRtmr index range (Rtmr.c:40-90); TdTcg2Dxe/Tcg2Dxe = DXE_DRIVER; CC protocol boot-services
  install (:2401); firmware's last extend at EBS (:2224); measure==execute (Image.c:1202-1468 +
  DxeTpm2MeasureBootLib.c:789-857); capsule null lib + no FMP (dsc:192, CapsuleService.c:125,
  DxeCapsuleLibNull.c:23-46).
- **[spec] (Intel TDX module, not firmware source):** TDG.MR.RTMR.EXTEND is not caller-gated (any TD
  software can extend RTMR0-3); RTMR extension is append-only and RTMRs reset only at TD build.
  These are the load-bearing architectural facts behind "append-after is possible but forge/suppress
  is not"; a verifier relies on the Intel TDX module spec for them, not on this firmware.
- **Not traced this pass (optional):** the memory type of the CCEL/TCG2 log region (log-tamper vs
  replay). Does not change the conclusion; flag if wanted.

## Net answer to lane2's question
An in-guest attacker **cannot forge or suppress** the firmware's measurements: MRTD is immutable, and
the RTMR/vTPM firmware prefix is append-only with no guest reset, and measure==execute removes the
load/measure split. What it CAN do is **append** its own extends to any RTMR/PCR (including RTMR0/1)
after the firmware's final (EBS) measurement - which is exactly why TDX attestation must be verified
by full-log replay to the register, treating anything past the firmware's EBS event as untrusted.
The only caller-authority gap (RTMR0/1 not firmware-exclusive) is an architectural property of the
TDX module, not a GCE firmware defect, and is neutralised by append-only + replay.
