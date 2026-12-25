# lane5: Tcg2ConfigPei / Tcg2PlatformPei +85 AutoGen (task from lane1)

Both link Tpm2DeviceLibDTpmSvsm (the SVSM vTPM device lib, lane3's U57 backport of e868ece3c7)
and both measure +85 AutoGen shift (identical). Tcg2Pei links the SAME lib but is only +12 -> Tcg2Pei
references/dedups most of the lib's declarations; Tcg2ConfigPei/PlatformPei don't, so they carry the
full count. Size: ~128-192 B from the target (lane1), so closest-to-IDENTICAL candidates.

The +85 = ~85 declaration lines (PCDs/GUIDs) the IMAGE's Tpm2DeviceLibDTpmSvsm.inf has that ours
lacks. NOT from any later upstream commit we can see:
- Upstream origin/master has exactly ONE later commit on these INFs: 460f2705b4 "Add Additional TPM
  Logging at DEBUG_SECURITY" (Mar 2020). It adds a 736-line code file Tpm2DeviceLibDTpmDump.c + one
  [Sources] line per INF -- NO new [Pcd]/[Guids]. So it is CODE (likely the 128-192 B size gap, worth
  backporting for byte-identity), NOT the +85 declaration shift.
- Our Tpm2DeviceLibDTpmSvsm.inf [Pcd] = 6 (PcdTpmBaseAddress, PcdActiveTpmInterfaceType,
  PcdCRBIdleByPass, PcdSvsmVTpmPresence, PcdSvsmVTpmBufferPtr, PcdConfidentialComputingGuestAttr),
  no [Guids]. 85 lines ~= 9 FixedAtBuild PCDs (81) + ~4 GUIDs, or similar.

So the +85 declarations are unrecoverable from our side alone -- need lane3's knowledge of what GCE's
actual vTPM device lib declares (U57 was a backport; GCE's version likely declares more PCDs/GUIDs,
or is a different revision). Handed to lane3 to co-investigate. Separately, 460f2705b4 (the dump code)
is a candidate backport for the 128-192 B size gap -- lane3's SecurityPkg lib, coordinate.

## U41 (460f2705b4) DECISION: image LACKS it -> do NOT backport (evidence-first, lane1)
Grepped the extracted TARGET Tcg2ConfigPei / Tcg2PlatformPei / Tcg2Pei for 460f2705b4's distinctive
DEBUG_SECURITY dump strings (== Auth Session ==, "- SHand:  0x%8X", "- PCR:    %d (0x%08X)", "%02X ",
"- AHash:", "...Unrecognized command! 0x%X", "...Unknown hash algorithm! 0x%04X", etc.):
- Tcg2ConfigPei: 0.  Tcg2PlatformPei: 0.  Tcg2Pei: the only hit was "Unknown hash algorithm %d",
  which is a DIFFERENT pre-existing string (no "!", "%d" not "0x%04X"), not the dump code. All the
  distinctive dump formats (SHand:/PCR:/== .. ==/%02X /AHash:) = 0 in every target module.
=> The image does NOT carry 460f2705b4. Do not take U41. (It is therefore also not the 128-192 B
   size gap; that gap is a separate small code difference, not this commit.)

## CONCLUSION for Tcg2ConfigPei/PlatformPei +85: Google-only vTPM-lib declarations (recorded, stop)
The +85 is ~85 declaration lines in GCE's Tpm2DeviceLibDTpmSvsm that our reconstruction lacks, not in
any upstream commit (460f2705b4 is the only later one and is code-only + absent from the image).
Per lane1: record as Google-only declarations in the vTPM device library and stop. The exact tokens
are unrecoverable from our side; if lane3's U57 recon knows GCE's declaration set, that closes it.
Handed to lane3. No U41.
