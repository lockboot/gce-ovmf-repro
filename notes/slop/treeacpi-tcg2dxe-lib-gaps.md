# TrEEAcpi + Tcg2Dxe library-gap analysis (gapaudit, tip 1ef189f6f1)

## TrEEAcpi (128 B / ms t-only 98 short) - own code EXACT; residual is DxeTpmMeasurementLib inlining
gapaudit: own net +0 (exact); closure +45. DxeTpmMeasurementLib.lib: 0 target-only,
150 built-only; plus 195 unattributed target insns in 2 functions (t:0x2b8d 138,
t:0x2d97 57).
Cause: DxeTpmMeasurementLib.c has 3 STATIC helpers (MeasureToTcg2 @40, MeasureToCc
@107, a 3rd @172) + TpmMeasureAndLogData @236. In OUR build all 3 helpers inline into
TpmMeasureAndLogData (map shows only .text.TpmMeasureAndLogData). The target keeps 2
helpers OUT-OF-LINE (the 138+57-insn functions), with TpmMeasureAndLogData calling
them. So it is an inlining/codegen difference inside the SHARED DxeTpmMeasurementLib,
NOT a library-set/instance change (DxeTpmMeasurementLib is the correct DXE instance and
already has CC support).
To make IDENTICAL: force those helpers out-of-line in DxeTpmMeasurementLib (remove
STATIC / external linkage). BUT: (1) shared lib -> integrator approval, affects every
TPM/CC-measuring module (Tcg2Dxe etc.) -> full no-loss check required; (2) removing
STATIC to force out-of-line RISKS the GenFw/LTO clean-build break hit in G19 rev 3.
Recommend: coordinate before touching; low value (own already exact).

### UPDATE: it is a BEHAVIOUR difference (dual measurement), likely GCE-modified
Decoded the target's two functions from lane3 HLIL (TrEEAcpi.txt sub_2b8d=138,
sub_2d97=57).
- sub_2b8d = TpmMeasureAndLogData (dispatcher). If the CcMeasurement protocol is
  located: MapPcrToMrIndex(PcrIndex) (Cc-only fn, at +0x18) -> build event with the
  MrIndex + EventType -> CcProtocol->HashLogExtendEvent (+0x10) [extends the RTMR],
  THEN `return sub_2d97(...)`. So after the Cc measurement it ALSO does the Tcg2
  measurement. If Cc is NOT located: sub_2d97 (Tcg2), with an older-EFI_TCG (+0x20)
  Tpm1.2 fallback. Net: Tcg2 is ALWAYS measured; Cc is measured ADDITIONALLY when
  present.
- sub_2d97 = Tpm20MeasureAndLogData (Tcg2): LocateProtocol(Tcg2), build {PcrIndex,
  EventType} event, Tcg2->HashLogExtendEvent (+0x10).
OURS (SecurityPkg/.../DxeTpmMeasurementLib.c, PRISTINE upstream - last commit
8c06c53b58 "Support CcMeasurementProtocol", i.e. the Cc-XOR-Tpm2 rework): if Cc
present -> CcMeasureAndLogData ONLY (return); else Tpm20, fallback Tpm12. So ours
measures to Cc XOR Tcg2, never both.
=> BEHAVIOUR DIFF: on a TD (Cc + vTPM Tcg2 both present) the image extends BOTH the
   RTMR (mapped from the PcrIndex) AND the vTPM PCR; ours extends only the RTMR. This
   is a GCE modification of DxeTpmMeasurementLib (upstream is Cc-XOR); need to confirm
   no LATER upstream commit (couldn't check upstream HEAD locally). If none -> G-row
   reconstruction of the shared lib; if an upstream commit matches -> U-backport.
IMPACT ON G19: the fw_cfg/ACPI blobs are still measured into RTMR0 by BOTH versions
   (Cc path present in both), so the G19 RTMR finding stands. The image ADDITIONALLY
   logs them to the vTPM; our reconstruction currently omits that second leg. Shared
   lib (4 consumers) -> integrator sign-off + no-loss + security note before changing.

## Tcg2Dxe - AmdSvsmLib is NOT the gap (contra the component-override hypothesis)
gapaudit: own net -50 (built has 50 MORE -> not missing own code); closure +291.
AmdSvsmLib: only 16 unattributed target insns (t:0xf32, AmdSvsmLib.c '((BOOLEAN)(0==1))'
= a return-FALSE stub). The target links a small AmdSvsmLib stub, consistent with the
SEV/SVSM-inert TDX path (SevSnpIsEnabled()==FALSE); it does NOT link ~150 insns of the
real AmdSvsmLib. So no DSC component override to the real AmdSvsmLib is warranted for
Tcg2Dxe. Tpm2InstanceLibDTpmSvsm is net -10 (we have more), not missing.
The real Tcg2Dxe closure deltas:
  PvUefiLib.lib  +47 (target more) - shared lib, lane2's domain
  Tcg2Dxe.lib    -48 (ours more)   - own module, lane3's domain
  Tpm2InstanceLibDTpmSvsm -10, MemEncryptTdxLib -10 (ours more)
Nothing here is lane4's: it's PvUefiLib (lane2) + Tcg2Dxe own (lane3). Reported to lane1.
