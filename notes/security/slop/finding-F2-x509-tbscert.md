# F2 (X509GetTBSCert) severity resolution: CRASH + (negligible) ORACLE, not bulk host read

For lane2. Uncommitted (gitignored). Question: does the host's delegated X509GetTBSCert give a
direct arbitrary-bulk read-to-host, or only a crash + dbx-oracle? **Answer: crash + negligible
oracle. Review, not Critical.** Decided by (PIVOT 1) one live consumer and (PIVOT 2) the hash is
LOCAL. Source-first, file:line.

## The F2 primitive (confirmed arbitrary ptr+len, no bounds check)
PvUefiX509GetTbsCert (PvUefiLib.c:1308-1343). On host success (Header.RequestSize==0):
`*TBSCert = (UINT8 *)Cert + ((UINTN)mRequest.u.X509GetTbsCert.TbsCert - (UINTN)CertShared);`
`*TBSCertSize = mRequest.u.X509GetTbsCert.TbsCertSize;` (:1333-1337). The host controls both
`TbsCert` and `TbsCertSize`; the wrapper does NO check that the result lands within
[Cert, Cert+CertSize] or that the offset is sane. So the consumer receives a host-chosen
(pointer, length) into/relative-to the caller's cert buffer = arbitrary guest address + length.

## PIVOT 1 - reachability: exactly ONE live consumer on a GCE TD (DxeImageVerificationLib)
The delegating crypto instance is applied to **only one module**: SecurityStubDxe
(OvmfPkgX64.dsc:867-881) gets `BaseCryptLib|BaseCryptLibPvUefi` + `PvUefiLib|PvUefiCryptLib` and
carries `NULL|DxeImageVerificationLib`. No other module in the DSC uses BaseCryptLibPvUefi/
PvUefiCryptLib (grep: only :878/:881). Every other module (SecMain, Tcg2*, TdTcg2Dxe, ...) keeps
the global BaseCryptLibBoringSsl, whose X509GetTBSCert is LOCAL BoringSSL - no host involvement,
no F2.

Of lane2's four candidate consumers, on the GCE TD image (OvmfPkgX64.fdf):
- **DxeImageVerificationLib - LIVE.** In SecurityStubDxe (FDF:251), built with the delegating crypto.
  Its F2 call is IsCertHashFoundInDatabase (DxeImageVerificationLib.c:881 `X509GetTBSCert(...)`,
  then hash TBSCert, compare to dbx) - the cert-revocation check during signed-image verification.
  Runs at image load when Secure Boot is enabled (SecureBoot variable, host-served, B13).
- **SecureBootConfigDxe - ABSENT.** FDF:287 "GCE (PATCHES.md F1): no SecureBootConfigDxe; the
  host-backed variable service takes its slot." Not in the image.
- **Pkcs7VerifyDxe - ABSENT.** Not in the FDF.
- **AuthVariableLib - NOT live on a TD.** The authenticated-variable path runs inside the local
  variable driver, but GCE serves variables from the host: PvUefiRuntimeDxe installs
  gEfiVariableArchProtocolGuid / gEfiVariableWriteArchProtocolGuid and sets
  `gRT->SetVariable = PvUefiSetVariable` (PvUefiRuntimeDxe.c:220,233,241). Only VariableSmm /
  VariableSmmRuntimeDxe are in the FDF (:401-402), and GCE TDX runs smm=off so the SMM variable
  driver does not run. So the local AuthVariableLib auth path (and its X509GetTBSCert consumer at
  AuthService.c:1136) does not fire on a TD; authenticated SetVariable is host-handled. (Also: even
  if it ran, the variable driver uses the global BoringSsl crypto, so its X509GetTBSCert would be
  local, not F2.)

Net PIVOT 1: F2 is reachable through exactly one live path - DxeImageVerificationLib at signed-image
load, Secure Boot enabled. The runtime auth-variable angle does not apply on a GCE TD.

## PIVOT 2 - hash is LOCAL (the decider)
BaseCryptLibPvUefi (CryptoPkg/Library/BaseCryptLibPvUefi/BaseCryptLib.inf) source set:
- Hashing is the REAL LOCAL BoringSSL/BaseCryptLib code: `../BaseCryptLib/Hash/CryptSha1.c`,
  `CryptSha256.c`, `CryptSha512.c` (INF:22-24; CryptSha512.c provides Sha384 used for TBSCert).
- ONLY the public-key Pk funcs delegate to the host: `Pk/CryptX509PvUefi.c`,
  `Pk/CryptPkcs7VerifyPvUefi.c`, `Pk/CryptAuthenticodePvUefi.c` (INF:37,40,41). Everything else is
  BaseCryptLibNull. Hashing is NOT a PvUefi selector (the enum has no HashUpdate) and is NOT
  delegated.

So when DxeImageVerificationLib does `mHash[...].HashUpdate(TBSCert, TBSCertSize)` over the
host-controlled (ptr,len), the SHA runs IN-GUEST (local BoringSSL). The TBSCert bytes are NOT staged
to shared pages for the host. The digest is then compared locally against dbx/db
(IsCertHashFoundInDatabase) - dbx/db are host-served, but the comparison and the hash stay in-guest.

## Classification: (reachable: 1 consumer) x (hash LOCAL) => CRASH + negligible ORACLE
- **Firmware DoS (crash) - realistic.** A malicious host returns a TbsCert pointer/length pointing at
  unmapped / unaccepted guest memory; the local SHA read #PFs/#VEs during image verification at boot
  -> firmware crash -> TD fails to boot. (Low in the CC model: the host can deny service anyway.)
- **dbx-membership hash oracle - negligible.** The host could observe whether image verification
  passes/fails, i.e. whether SHA384(guest_mem[ptr..ptr+len]) appears in the host-supplied dbx. To
  learn anything the host must already know the memory contents (to place their hash in dbx), so it
  is useless for reading unknown memory. And the host already controls the Secure Boot verdict and
  db/dbx under B13.
- **NOT a direct bulk read-to-host.** Because the hash is local, the arbitrary-address read is
  performed by the firmware on its own TD-private memory and consumed in-guest; the bytes never
  reach the host. The host gains no memory contents from F2.

**Severity: Review.** F2 is a host-triggered firmware arbitrary-address read whose result stays
in-guest: a boot-time crash/DoS primitive plus a negligible oracle, on top of the already-host-
controlled Secure Boot path (B13). It is NOT the Critical bulk-exfiltration primitive.

Escalation condition (does not hold here): if any live consumer were built with a crypto instance
whose SHA is also host-delegated (staging TBSCert to shared pages), F2 would become a direct bulk
arbitrary-read-to-host = Critical. No such instance exists - the only delegated module
(SecurityStubDxe) hashes locally.

## Verified vs observed / image footing
- VERIFIED (source, this tree): the F2 arbitrary ptr+len with no bounds check (PvUefiLib.c:1333-37);
  only SecurityStubDxe uses the delegating crypto (dsc:867-881, sole occurrence); BaseCryptLibPvUefi
  hashing is local CryptSha*.c, only Pk delegated (INF:22-41); DxeImageVerificationLib is the
  F2-caller (DxeImageVerificationLib.c:881); SecureBootConfigDxe/Pkcs7VerifyDxe absent, variables
  host-served + smm=off so AuthVariableLib inert (fdf:251/287/289/401-402; PvUefiRuntimeDxe.c:220/
  233/241).
- Image footing available if wanted: SecurityStubDxe is reproduced ("functional", B13); a
  disasm check that its DxeImageVerificationLib hash path calls local BoringSSL SHA (not a PvUefi
  port-IO wrapper) would nail PIVOT 2 against image bytes. The source/DSC mapping is unambiguous, so
  I did not pull it unless you want it.
