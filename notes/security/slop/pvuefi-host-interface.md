# PvUefi host interface: attack-surface review

Defensive review (no source changes). Threat model: TDX / SEV-SNP, the hypervisor/host is
UNTRUSTED. The guest talks to the host over the PvUefi channel (I/O 0xAD80+4*Reg, magic port 0xAD90,
request block PVUEFI_REQUEST_V1 = 0x145b0 bytes). Every byte the host writes back is attacker
controlled: the status word (PVUEFI_REQUEST_HEADER.RequestSize), every size/length/offset, every
pointer, the response data, the feature word, and the Secure Boot verdicts.

Reading copy: our reproduced GooglePkg/Library/PvUefiLib/PvUefiLib.c (byte-matched in large parts),
confirmed against the image where noted. Line numbers are our source at the current tip (69c518cae1 +
the helper WIP); image addresses are the target .efi.

Transports:
- Boot-time / non-virtual: request marshalled into mRequest (a 0x145b0 struct bracketed by 4 KiB guard
  pages) or copied to the fixed shared region PcdOvmfPvUefiSharedMemBase (mRequestSharedVA); the host
  reads/writes that shared memory, guest spins on PvUefiRead(0).
- Confidential staging (SEV/TDX, boot-time): crypto buffers are copied into freshly AllocatePages'd
  "shared" pages (SEV C-bit cleared / TDX shared-bit set), host sees only those; copy-back is bounded
  by the caller's ORIGINAL size.
- Runtime (post-SetVirtualAddressMap, confidential): PvUefiCall gates to PvUefiPortIOCall, which streams
  mRequest through the XMM file via TDCALL (TdVmCallStreamGce). Same mRequest consumption logic -> the
  memory-safety findings below also fire at runtime, in the OS kernel's context (section 4).

Consumers reviewed: PvUefiLib (default/crypt/runtime instances), PvUefiPei (wraps GetVariable/
GetNextVariableName), PvUefiRuntimeDxe (runtime variable service), SecurityStubDxe crypto (B13).

## 1-2. Host-reply fields consumed, and their bounds

| Site (our src) | Host-controlled field | Used for | Bounded before use? |
|---|---|---|---|
| GetVariable 897/913 | Header.RequestSize | returned EFI_STATUS | n/a (status) |
| GetVariable 899/902/908 | u.GetVariable.DataSize (OutSize) | CopyMem length into caller Data | ONLY vs caller *DataSize (TooSmall); NOT vs source array 0x14480 or MaxDataSize -> F1 |
| GetVariable 908 | u.GetVariable.Data[0x14480] | copied into caller buffer | source array fixed 0x14480; length OutSize can exceed it -> F1 |
| GetVariable 910 | u.GetVariable.Attributes | *Attributes out | opaque value, no check (benign) |
| GetNextVariableName 997 | u...VariableName[0x80] | StrLen (then StrnCpyS) | NO null-termination guarantee -> F4 |
| GetNextVariableName 1002 | u...VendorGuid | *VendorGuid out | opaque (benign) |
| QueryVariableInfo 1040-1042 | Maximum/Remaining/MaximumVariableSize | out params | MaximumVariableSize capped to MaxDataSize; other two unchecked -> F7 |
| Pkcs7GetSigners 1258/1271 | Header.RequestSize | verdict + return | double-fetch -> F5 |
| Pkcs7GetSigners 1259/1260 | u...BufferSize/CertSize | size sanity | ASSERT only (no-op in RELEASE); copy-back uses caller's original *StackLength/*CertLength so copy is BOUNDED |
| Pkcs7GetSigners 1261/1262 | StackShared/CertShared contents | extracted signer certs | content host-chosen (delegation) -> F3 |
| X509GetTbsCert 1296/1308 | Header.RequestSize | verdict + return | double-fetch -> F5 |
| X509GetTbsCert 1301-1303 | u...TbsCert (pointer), TbsCertSize | caller's *TBSCert / *TBSCertSize | NEITHER offset nor size bounded vs CertSize -> F2 |
| AuthenticodeVerify 1181 | Header.RequestSize | verdict | fully host-decided -> F3 |
| MaxDataSize 227 (via mFeatures) | reg-3 feature bits | request-size cap, policy | mFeatures masked 0x3F0000; MaxDataSize in {0x447c,0x2f7c,0x1447c} all < 0x14480 -> F6 |
| GetFirmwareInfo | FirmwareVersion var, DataSize | version string -> PCR | DataSize==4 is ASSERT (no-op RELEASE); host already controls the value |

Bounded / not findings (positive): SetVariable (953) CopyMem into mRequest.Data is bounded (DataSize <
MaxDataSize < 0x14480). Confidential copy-back (CopyFromSharedPages) is bounded by the caller's original
*StackLength/*CertLength / OutSize, so WRITES into caller buffers don't overflow. The 4 KiB guard pages
bracketing mRequest blunt small OOB reads past the response arrays (they hit guest guard bytes first).

## 3. Double-fetch / TOCTOU
- The copy LENGTH in GetVariable is fetched once into OutSize (899) and reused (901/902/908): no
  length double-fetch. Good.
- Header.RequestSize is read TWICE in GetVariable (897 then 913), Pkcs7GetSigners (1258 then 1271) and
  X509GetTbsCert (1296 then 1308): validate-then-reuse of a host-shared field. On the boot-time shared
  path the host can change it between the two reads, so the returned status may differ from the one that
  gated the copy. No memory-safety impact found (it is only the status), but it is a genuine TOCTOU -> F5.
- Response DATA (not length) can change mid-copy on the shared path (host still owns the page); that only
  lets the host choose the bytes, which it already does. Not separately exploitable.

## 4. Runtime path (post-SetVirtualAddressMap)
After SVAM the runtime instance's gRT->GetVariable = PvUefiGetVariable runs in the OS kernel's virtual
address space, streaming mRequest via XMM/TDCALL. The GetVariable logic is identical, so F1 (host-length
OOB read from the fixed Data array) fires THERE TOO -> a host-triggered out-of-bounds read in OS runtime
context = an OS-kernel memory-safety exposure, not merely a firmware one. This raises F1's severity.

## 5. Secure Boot delegation (B13)
Authenticode / PKCS7 / X.509 are NOT verified in the guest; each call stages inputs to shared memory and
asks the host for the answer:
- AuthenticodeVerify: the host returns the verdict (RequestSize). The guest does no independent check.
- Pkcs7GetSigners: the host returns the verdict AND writes the "extracted" signer cert stack / trusted
  cert into the shared buffers, which the guest copies back and trusts.
- X509GetTbsCert: the host returns where the TBS cert is (a pointer/offset) and its size; the guest
  hands that region to its caller to hash.
Under the stated threat model (host untrusted) this means a lying host can declare ANY image's
Authenticode signature valid, return attacker-chosen PKCS7 signers, and point the "TBS cert" anywhere.
Secure Boot is therefore NOT a security boundary against the host on this platform; it only defends
against a non-malicious host / in-guest tampering. Whether that is acceptable is a GCE design decision,
but it must be stated plainly in the trust model.

## 6. Ranked findings (for SECURITY.md)

F1 [HIGH, verified] GetVariable copies a host-chosen length from a fixed-size response array.
  PvUefiLib.c:908 CopyMem(Data, mRequest.u.GetVariable.Data, OutSize); OutSize = host DataSize (899).
  Guarded only by TooSmall = (*DataSize < OutSize) (901) i.e. the caller's buffer size; never checked
  against the 0x14480 source array nor MaxDataSize. A host returning OutSize > 0x14480, when the caller's
  buffer is >= OutSize (the standard two-call GetVariable pattern, where the caller sized its buffer from
  the host's first reply), reads (OutSize - 0x14480) bytes past mRequest.u.GetVariable.Data into
  GuardAfter and adjacent .data, copied into the caller's buffer = host-triggered OOB read / guest
  memory disclosure. Fires at runtime in OS context (section 4). Image: PvUefiPei sub_89cb7d /
  PvUefiRuntimeDxe GetVariable ~0x4e73; the image's response path has the same *DataSize-vs-OutSize
  compare (cmpq @0x89971f) and NO 0x14480/MaxDataSize bound. Proposed: HIGH (runtime), MEDIUM (boot only).
  Fix idea (for the owner, not this review): clamp OutSize to MaxDataSize / the Data array before CopyMem.

F2 [HIGH, verified] X509GetTbsCert trusts a host pointer offset + size with no bounds check.
  PvUefiLib.c:1301-1303 *TBSCert = Cert + ((UINTN)host.TbsCert - (UINTN)CertShared); *TBSCertSize =
  host.TbsCertSize. The offset and size are host-controlled and never validated to lie within
  [0, CertSize). The caller then reads *TBSCert[0..*TBSCertSize] (hashes the TBS cert for Secure Boot)
  = host-chosen OOB read at an arbitrary offset from the caller's Cert buffer. Crypt instance only
  (SecurityStubDxe). Image: sub_407462. Proposed: HIGH. Fix idea: require offset < CertSize and
  offset + TbsCertSize <= CertSize.

F3 [HIGH, design/inferred] Secure Boot verification is delegated to the untrusted host (B13).
  AuthenticodeVerify (1181), Pkcs7GetSigners (1258-1262), X509GetTbsCert (1296) take the host's verdict
  and host-written results with no in-guest cryptographic check. Under host-untrusted TDX/SEV, Secure
  Boot gives no protection against the host. Already partly in PATCHES "SEV-SNP/SVSM"/B13 notes; this
  states the consequence. Proposed: HIGH as a trust-model statement (or "by design, documented" if GCE
  accepts it). Inferred (design), evidence is the delegation itself.

F4 [MEDIUM, verified] GetNextVariableName StrLen on a non-NUL-terminated host buffer.
  PvUefiLib.c:997 Need = (StrLen(mRequest.u.GetNextVariableName.VariableName) << 1) + 2 over the host
  VariableName[0x80] with no guarantee the host NUL-terminated it within 0x80 -> OOB read past the array
  (and StrnCpyS at 1003 likewise reads the source up to the caller-derived length). Bounded-ish (adjacent
  mRequest / guard), and the result only reaches the caller if it fits, so mostly an in-guest OOB read.
  Image: PvUefiPei sub_89cd59. Proposed: MEDIUM. Fix idea: bound the scan to 0x80 (StrnLenS).

F5 [LOW, verified] Double-fetch of Header.RequestSize (status TOCTOU).
  GetVariable 897/913, Pkcs7 1258/1271, X509 1296/1308. The validated status and the returned/used status
  are separate reads of a host-shared field. No memory-safety impact identified. Proposed: LOW
  (robustness). Fix idea: read RequestSize once into a local.

F6 [LOW, verified] Host feature word drives sizing/policy.
  mFeatures = PvUefiRead(3) & 0xFFFF0000, NegotiateFeatures masks to 0x3F0000 (227/MaxDataSize). Bounds
  stay < 0x14480; policy bits (BIT18 fallback emulation, BIT21 SNP-AP) are host-chosen but the host owns
  the channel anyway. Proposed: LOW / informational.

F7 [LOW, verified] QueryVariableInfo returns host storage figures unchecked.
  PvUefiLib.c:1040-1041 Maximum/RemainingVariableStorageSize copied straight to the caller; only
  MaximumVariableSize is capped (to MaxDataSize). A lying host misreports storage; no memory-safety
  impact. Proposed: LOW / informational.

## Notes for the integrator
- F1 and F2 are the memory-safety ones and both are host-triggered OOB READS of guest memory (F1 also at
  OS runtime). Neither is a write-overflow of a caller buffer (those copy lengths are bounded by the
  caller's own sizes). Recommend confirming F1 against PvUefiRuntimeDxe's GetVariable disasm and F2
  against sub_407462 before rating in SECURITY.md.
- All findings are in reconstructed-but-byte-matched code; the logic is the image's. Marked verified
  where the image was spot-checked (F1), otherwise verified-in-source.
- No fixes applied (defensive review only). Fix ideas are for the code owner to weigh against byte-fidelity.
