# TASK G - host control over the asym-crypto verdict: measured-backstopped vs unmeasured-trust

For lane2. Uncommitted (gitignored). Question: does B13 (host decides the asym-verdict) bite beyond
"Secure Boot policy is theater," i.e. is there a LIVE consumer where a forged "valid" changes
firmware behaviour with NO measured record? **Answer: no. Every live asym-verdict consumer is
MEASURED-BACKSTOPPED.** The host controls the pass/fail decision end-to-end, but it cannot run
unmeasured code: every image it forces to load is measured into RTMR1 by an independent, local,
append-only handler. Source-first, file:line.

## Part 1 - live consumers of a host-returned asym VERDICT: exactly ONE
Only SecurityStubDxe links the delegating crypto (BaseCryptLibPvUefi + PvUefiCryptLib; sole DSC
occurrence, TASK E/F), carrying DxeImageVerificationLib. So the only module that can receive a
host-delegated asym verdict is **DxeImageVerificationLib** (image load via Security2
FileAuthentication, when Secure Boot is enabled). What it actually calls:
- **AuthenticodeVerify** (PvUefi selector 6) - the PE Authenticode signature verdict:
  DxeImageVerificationLib.c:1336 (IsForbidden vs dbx) and :1541 (verify vs db). HOST-DELEGATED bool.
- Pkcs7GetSigners (selector 7) - :1373, extracts signer certs (host-provided; length-safe, TASK E).
- X509GetTBSCert (selector 8) - :881, for the dbx cert-hash revocation check (result hashed LOCALLY,
  TASK F).

What is NOT a host verdict (stubbed in the PvUefi instance, `ASSERT(FALSE); return FALSE;`):
- Pkcs7Verify (CryptPkcs7VerifyPvUefi.c:275) and X509VerifyCert/X509VerifyCertChain
  (CryptX509PvUefi.c:260,662). Not delegated, and DxeImageVerificationLib does not call them (grep:
  only the three above). They fail-closed (FALSE) if ever called.

Other candidate consumers are NOT live on a GCE TD (re-confirmed, covers Pkcs7/Authenticode too, not
just X509): SecureBootConfigDxe ABSENT (fdf:287), Pkcs7VerifyDxe not in FDF, AuthVariableLib inert
(variables host-served via PvUefiRuntimeDxe + smm off; and it would use local BoringSsl anyway). Any
module using the global BaseCryptLibBoringSsl verifies LOCALLY - no host verdict (the host still
controls the db/dbx key material, but that is B13 key-material control, not a returned verdict).

## Part 2 - consequence of a forged "valid": measured-backstopped

| live asym-verdict consumer | verdict fn (host) | consequence of forged "valid" | measured? | class |
|----|----|----|----|----|
| DxeImageVerificationLib (PE image load, Secure Boot on) | AuthenticodeVerify (6) | the PE image LOADS and executes | YES - PE image measured into **RTMR1** (PCR4 app / PCR2 driver -> MapPcrToMrIndex -> RTMR1) by DxeTpm2MeasureBootLib, an INDEPENDENT Security2 handler, local SHA, append-only (TASK C measure==execute) | **measured-backstopped** |
| G38 shim-fallback loader | (same AuthenticodeVerify at load) | the CSV-named image boots | YES - same LoadImage path -> measured==executed into RTMR1; Secure Boot still applies at load (G38) | **measured-backstopped** |
| MokList / MokListX (G20/GSetup) | n/a | - | - | NOT a firmware verdict consumer: no firmware reader (grep: only GSetup writes them); they are host-served variables consumed by shim post-firmware (shim itself is a measured image) |
| any verdict-gated protocol-install / boot decision | - | - | - | none found: DxeImageVerificationHandler's verdict gates LOAD only (returns EFI_SUCCESS/EFI_ACCESS_DENIED to FileAuthentication); no unmeasured side effect |

Key mechanism: the verdict handler (DxeImageVerificationLib) and the measure handler
(DxeTpm2MeasureBootLib) are two INDEPENDENT Security2 handlers invoked by the same FileAuthentication.
A forged "valid" makes the verify handler return success -> the image loads -> the measure handler
measures the loaded buffer into RTMR1. The host cannot get the image to run WITHOUT it landing in
RTMR1 (and it cannot run a different image than measured - TASK C: measure==execute, single read).
PE-image measurement goes to a REAL RTMR (RTMR1), not the PCR0->MRTD black hole (measurement-map),
so it is in the CC event log a verifier replays.

## Part 3 - is any local crypto constraining the host? Trust decision = pure host boolean; measurement = local backstop
- **Trust decision: pure host boolean end-to-end.** The AuthenticodeVerify verdict is host-delegated
  (selector 6); the trust anchors db/dbx/PK/KEK are host-served (B13); the dbx-revocation hash is
  computed locally but over a host-controlled (ptr,len) from X509GetTBSCert (F2) and compared against
  host-served dbx. No local nonce, no local trust anchor, no local chain-verify (stubbed FALSE). So
  nothing local constrains the host's pass/fail.
- **Measurement: the one local, host-unforgeable primitive.** The loaded image is hashed in-guest
  (local BoringSSL SHA) and extended into RTMR1 (local TDG.MR.RTMR.EXTEND, append-only, TASK C). The
  host can neither forge nor suppress this.

## Conclusion (reassuring, with one caveat)
B13 makes Secure Boot *policy* theater - the host decides what passes, both via the delegated
AuthenticodeVerify verdict and via the host-served db/dbx - BUT it does NOT extend to running
unmeasured code. There is **no unmeasured-trust asym-verdict consumer** in GCE's firmware build:
the single live consumer (DxeImageVerificationLib) gates only image load, and every loaded image is
measured into RTMR1 by the independent local measure handler. A remote attestation verifier that
replays the RTMR/CCEL image log therefore sees exactly what ran, regardless of the forged verdict.

Caveat for relying parties: this backstop only helps a verifier that checks the measured image list
(RTMR1/2 + CCEL). A party that instead trusts a host-influenced "Secure Boot enabled / image
verified" claim (the SecureBoot variable and the verdict are both host-controlled) would be misled -
but the measured-boot record itself is sound and host-unforgeable.

## Verified vs observed
- VERIFIED (source, this tree): sole delegating module = SecurityStubDxe (TASK E/F); the delegated
  verdict = AuthenticodeVerify (DxeImageVerificationLib.c:1336,1541), Pkcs7GetSigners :1373,
  X509GetTBSCert :881; Pkcs7Verify/X509VerifyCert stubbed FALSE (CryptPkcs7VerifyPvUefi.c:275,
  CryptX509PvUefi.c:260,662); PE image measured to RTMR1 (DxeTpm2MeasureBootLib.c:434-439,466 PCR4/2
  -> MapPcrToMrIndex); independent measure vs verify handlers (TASK C); MokList no firmware consumer;
  other consumers not live (TASK F, fdf:287 + PvUefiRuntimeDxe variable arch).
- [spec] (unchanged from TASK C): RTMR extend append-only / reset-at-build-only (TDX module).
