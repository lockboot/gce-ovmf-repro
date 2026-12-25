# SECURITY.md deepen-and-verify: Tcg2 / measurement-gate slice (lane2)

NOT COMMITTED (security hold, per user: hold for triage). My slice of the verify pass; lane4 has the
TDVF-metadata/MRTD-coverage (Task A) and missing-CVE backports (Task B). Each item below: the SECURITY.md
claim, what I confirmed, and the evidence (our source line + image address). Threat model: host untrusted.

## 1. "The host decides which TPM measurements happen" (G46) -- UPGRADE: reconstructed -> IMAGE-VERIFIED
Claim: both Tcg2Pei and Tcg2Dxe check whether the host supplied a firmware version; if present, PCR0
firmware-blob + POST-code are skipped; if absent, everything except {GPT, PCR>6, CRTM@PCR0, bootapp@PCR4}
is skipped; skipped events are neither extended nor logged yet the call returns success.
VERIFIED:
 - Source: ShouldProcessHashExtendEvent at Tcg2Dxe.c:1213-1250 and Tcg2Pei.c:440-460. Present branch
   (Tcg2Dxe 1238-1239): return (PcrIndex!=0) || (EventType!=EV_EFI_PLATFORM_FIRMWARE_BLOB &&
   EventType!=EV_POST_CODE). Absent branch (1246-1249): return (EventType==EV_EFI_GPT_EVENT) ||
   (PcrIndex>6) || (EV_S_CRTM_VERSION && PCR0) || (EV_EFI_BOOT_SERVICES_APPLICATION && PCR4). The gate is
   consulted in the hash/extend path (Tcg2Pei.c:500, Tcg2Dxe analog).
 - Image CONFIRMED (Tcg2Pei 0x8cf88c-0x8cf8e9): 0x8cf88e callq 0x8cda3a (PvUefiGetFirmwareInfo);
   0x8cf893 cmpb $0,0x80(%rax) (VersionPresent at +0x80); je to the absent branch. Present branch
   0x8cf89c-8cf8b4: (PcrIndex!=0) || (EventType!=0x80000008[FW_BLOB] && !=0x1[POST_CODE]). Absent branch
   0x8cf8b6-8cf8de: (EventType==0x8[EV_S_CRTM_VERSION] && PCR0) || (EventType==0x80000006[EV_EFI_GPT_EVENT])
   || (PcrIndex>6) || (EventType==0x80000003[EV_EFI_BOOT_SERVICES_APPLICATION] && PcrIndex==4). Byte-for-
   structure identical to the reconstruction. Rating stays Critical; evidence now image-level (address).
 - Accuracy: SECURITY.md's wording is exact. (Note EV_EFI_GPT_EVENT = 0x80000006, EV_S_CRTM_VERSION = 0x8;
   all EV_EFI_* are EV_EFI_EVENT_BASE 0x80000000 + n, as the image immediates show.)

## 2. "Host supplies the measured firmware version" (G21/G44) -- VERIFIED (source) + gate link image-confirmed
Claim: PvUefiLib reads host var FirmwareVersion, builds "GCE Virtual Firmware v%u", which Tcg2Pei extends
into PCR0 as the CRTM version (G44) replacing the built-in version string; host chooses that PCR0 event.
VERIFIED:
 - PvUefiGetFirmwareInfo (PvUefiLib.c) reads L"FirmwareVersion" (vendor GUID A2858E46-...), version!=0 ->
   UnicodeSPrint "GCE Virtual Firmware v%u"; version 0 / NOT_FOUND -> L"" (empty); sets VersionPresent at
   object +0x80 = (version != 0).
 - Tcg2Pei MeasureCRTMVersion (Tcg2Pei.c:554-581): FirmwareInfo = PvUefiGetFirmwareInfo();
   TcgEventHdr.EventType = EV_S_CRTM_VERSION; EventSize = StrSize(FirmwareInfo); extends FirmwareInfo.
   So the CRTM-version event CONTENT is the host-derived string (upstream used PcdFirmwareVersionString).
 - Image: the getter is sub_8cda3a (called by the gate at 0x8cf88e), confirming the +0x80 VersionPresent
   source. Rating stays Critical; wording exact.
 - DEEPENING (worth adding): the host controls the PCR0 CRTM event in BOTH states. With a version it is
   "GCE Virtual Firmware v%u"; with NO version PvUefiGetFirmwareInfo returns an EMPTY string AND the G46
   absent-policy explicitly keeps EV_S_CRTM_VERSION@PCR0 -- so an empty CRTM-version event is still
   measured. So "host chooses that PCR0 event" holds even when the host supplies nothing: it chooses
   between a named version and an empty CRTM record, and simultaneously (G46) collapses the rest of PCR0.

## 3. Measurement-map entries (TdTcg2Dxe.c:966 / :1358) -- VERIFIED (source; upstream TDVF logic)
Claim: PCR0 maps to MRTD (MapPcrToMrIndex, :966) and the MRTD cannot be extended at runtime
(TdHashLogExtendEvent rejects it, :1358-1361), so firmware PCR0 events have no RTMR home.
VERIFIED in source:
 - TdTcg2Dxe.c:966-967: if (PCRIndex == 0) MrIndex = CC_MR_INDEX_0_MRTD; (PCR1-7 -> RTMR0, 8-15 -> RTMR1,
   per 969-973). :1358-1361: if (MrIndex == CC_MR_INDEX_0_MRTD) { DEBUG "MRTD cannot be extended in TDVF";
   return/early } -- extend of the MRTD index refused.
 - This is UPSTREAM TDVF behaviour (not a GCE change), reproduced; the logic is definitionally in the
   image (same upstream driver). The SECURITY.md consequence ("Firmware PCR0 events absent from the TDX
   RTMRs; only copy is the host-gatable vTPM") is therefore sound. The two lines underpin it; verified.
 - This closes the loop with items 1-2: PCR0 CRTM (G44) + the GCE NonHostInfo (G35) + PCR0 FW-blob/POST
   land on PCR0 -> MRTD (launch-only, unextendable at runtime) -> no RTMR record; their sole runtime copy
   is the vTPM leg (G60), itself behind the G46 gate (item 1). The chain is now fully source/image-checked.

## Net for this slice
G46 upgraded to image-verified (address 0x8cf88c); G21/G44 firmware-version chain verified with the
image gate-link; measurement-map TdTcg2Dxe lines verified. One substantive DEEPENING to fold into
SECURITY.md's G21 "Host supplies the measured firmware version" entry: the host steers the PCR0 CRTM event
even when it supplies no version (empty CRTM string still measured; rest of PCR0 collapsed by G46). No
claim found to be wrong or overstated in this slice. Nothing committed.

---

# lane4 Task A/B results folded in (verified-vs-observed; still NOT committed)
Source: work/lane4/notes/security/taskAB-verification.md (lane4, security hold). No claim wrong/overstated.

## TASK A -- MRTD / TDVF metadata / G54 (all correct)
- "MRTD = BFV only": UPGRADE -> IMAGE-VERIFIED. lane4 parsed the TDVF metadata table directly from
  images/gce-ovmf-tdx-624ac419.fd @ file offset 0x1ff790 (sig 'TDVF', v1, 6 sections):
  sec0 BFV attr=0x1 (EXTENDMR); sec1 CFV attr=0 (Secure Boot default vars @0xffe00000, NOT measured);
  sec4 TD_HOB attr=0; sec2/3/5 TEMP_MEM attr=0. Matches IntelTdxMetadata.asm:66-112 exactly.
  -> Confirms SECURITY.md: only the boot firmware volume is extended into the MRTD; the Secure Boot
     default variable store (CFV) is NOT in the launch measurement.
- G54 (host-controlled resource descriptors / 2TiB clamp): TD_HOB attr=0 image-confirmed (sec4). SEC
  logic VERIFIED in source: SecTdxHelper.c:390 BIT28, :420 BASE_2TB, :432 (UNACCEPTED && bit28),
  :442-456 clamp to 2TiB; ValidateHobList mask :624-650 includes the bit; valid-ResourceType table
  :560-569 literally lists bit-28 (the upstream "by mistake" entry, reproduced verbatim). Image footing:
  SecMain instruction-complete (module-status:34), not a fresh byte-diff.

## TASK B -- missing upstream security fixes (all correct)
- PRESENT U1+U42 (no TDVMCALL path leaks RBP): UPGRADE -> IMAGE-VERIFIED by immediate scan. lane4 scanned
  the image: `mov ecx,0xffcc` (b9ccff0000) at 0x1cf2e5 and 0x1d1528; vulnerable `mov ecx,0xffec` = ZERO
  hits. Source TdVmcallCpuid.nasm:12 mask 0xffcc. -> SECURITY.md can say "image immediate scan: 0xffcc x2,
  no 0xffec".
- PRESENT U41 (c212fec9cf SNP VMPL0 terminator): VERIFIED source (SecSnpSystemRamValidate.c SevSnpIsVmpl0
  compares UINT32 Status != 0, gate live @:83); image via SecMain repro.
- PRESENT U17 (PixieFail CVE-2023-45234/45235): VERIFIED source (PxeBcDhcp6.c:1356
  PxeBcCacheDnsServerAddresses has the length-validation fix); image = OBSERVED (UefiPxeBcDxe not tracked
  byte-exact). Can be firmed by extract+compare if wanted.
- ABSENT CVE-2023-45236 (TCP ISN predictable): VERIFIED source -- TcpMisc.c:514 TcpGetIss is the pre-fix
  predictable counter (mTcpGlobalIss += TCP_ISS_INCREMENT_1); image = observed via identical-module repro.
- ABSENT CVE-2023-45237 (weak network PRNG): VERIFIED source. Anchor: DxeNetLib.c:896-915,
  NetRandomInitSeed is the pre-fix weak version -- seeds from gRT->GetTime (hour/day/min/sec/nanosec/year,
  XOR-combined) + gBS->GetNextMonotonicCount: predictable low-entropy time-based seed. No RngLib /
  GetRandomNumberNN / EFI_RNG_PROTOCOL call anywhere in it. The fix 4c4ceb2ceb (secure RNG seed) is
  ABSENT -> weak PRNG present. Image = observed via identical-module repro.
- ABSENT U52 (fecf55a66a #VC APIC-page): VERIFIED source (CcExitVcHandler.c:128 still returns 0 for the
  LocalApic page); image via SecMain disasm per U52-v ledger. SEV-ES/SNP only, inert on TDX.

## Footing caveat (keep in SECURITY.md)
BFV/MRTD and SEC+TDVMCALL items have strong image footing (direct metadata parse / immediate scan /
instruction-complete SecMain). The network items (PixieFail present; ISN/PRNG absent) are source-solid but
their image footing is identical-module-repro/observed -- weaker. KEEP SECURITY.md's "network stack little
used at boot" qualifier. Two open firm-ups available from lane4: (a) extract+compare UefiPxeBcDxe/TcpDxe for
image-firm network footing; (b) locate the CVE-2023-45237 PRNG site. (a) deferred (qualifier covers it);
(b) DONE -- PRNG site located (DxeNetLib.c:896-915), 45237 upgraded observed -> verified(source). No
TASK B item remains OBSERVED-only.
