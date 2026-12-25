# TASK E - PvUefi per-call review (lane4 set: 0,3,5,6,7,0xb,0xc)

For lane2 (fold into pvuefi-interface-spec.md section 3.2). Uncommitted (gitignored). Source:
edk2/GooglePkg/Library/PvUefiLib/PvUefiLib.c. Framing: every call runs PvUefiInitRequest (:805) which
ZeroMems the whole 0x145b0 request (:819), sets Version=1/Call/RequestSize(=EFI_UNSUPPORTED in; EFI_STATUS
back). Trust direction per field + the F1/F2 host-controlled-return-size OOB review. verified = source,
this tree.

Headline: **Pkcs7GetSigners(7) is SAFE against the F1 class** (not a HIGH); **RegisterLockedVariable(0xc)
is a host-trust finding** (a security-control-shaped call that the untrusted host enforces). The other
five are clean guest->host with status-only returns.

================================================================================================
## (7) Pkcs7GetSigners  -- reviewed HARD per lane2; VERDICT: no F1 OOB

Wrapper PvUefiPkcs7GetSigners (:1218-1306). Request union Pkcs7GetSigners (:80-87):
| off | type | name | trust |
|-----|------|------|-------|
| +0x10 | VOID* | P7Data | guest->host (shared-page PA; host reads) |
| +0x18 | UINTN | P7Length | guest->host |
| +0x20 | VOID* | CertStack | shared-page PA; **host writes** the signer stack into it |
| +0x28 | UINTN | BufferSize | in: caller buffer size; back: host-written size (the F1 shape) |
| +0x30 | VOID* | TrustedCert | shared-page PA; host writes |
| +0x38 | UINTN | CertSize | in: caller size; back: host size |

Flow: `StackIn=*StackLength; CertIn=*CertLength` snapshotted (:1237-1238). Buffers staged to shared pages
sized StackIn/CertIn (:1280-1281). BufferSize set to *StackLength (:1286). PvUefiCall (:1290). On success
(Header.RequestSize==0):
- `ASSERT (StackIn == mRequest...BufferSize)` and `ASSERT (CertIn == ...CertSize)` (:1293-1294) -- the
  host-returned size is read ONLY into a DEBUG ASSERT (compiled out in RELEASE).
- `CopyFromSharedPages (CertStack, StackShared, *StackLength)` and `(TrustedCert, CertShared, *CertLength)`
  (:1295-1296) -- the copy length is the caller's own `*StackLength`/`*CertLength` (== StackIn/CertIn,
  never overwritten by the host), and the source shared buffer is that same size.

**Why it is NOT F1:** the host-returned BufferSize is never used as a copy length and is never written
back to the caller's `*StackLength`/`*CertLength`. The copy-back is bounded by the caller's own
allocation on both src (shared, sized StackIn) and dst (caller buffer, size StackIn). A malicious host
that returns a larger BufferSize changes nothing on the guest side (RELEASE: ASSERT gone; copy still uses
*StackLength). Contrast F1/F2, where the host-returned size drives the copy. So **no host-controlled OOB
write/read into the caller buffer**. The returned signer-cert *content* is host-controlled (expected under
B13: the host fronts Secure Boot crypto), but it is length-safe. Rating: not a finding (safe). Note the
wire format carries the dangerous F1 shape; the safety is purely in the wrapper bounding by caller size.
Minor: with CertStack==NULL && TrustedCert==NULL the inner block is skipped and PvUefiCall is never issued
(returns the InitRequest EFI_UNSUPPORTED) -- no size-probe pass, but no security impact.

================================================================================================
## (0xc) RegisterLockedVariable  -- genuine unknown; VERDICT: host-trust finding (Review)

Wrapper PvUefiRegisterLockedVariable (:1074-1095). Reuses the GetVariable union member's head:
| off | type | name | trust |
|-----|------|------|-------|
| +0x10 | CHAR16[0x80] | VariableName (StrnCpyS, max 0x7f) | guest->host |
| +0x110 | EFI_GUID | VendorGuid | guest->host |
Status back; **no host-written buffer** -> no OOB. Memory-safe.

What it does: it is the one method of GCE's `PVUEFI_VARIABLE_LOCK_PROTOCOL` (GooglePkg.dec:27; consumer
PvUefiRuntimeDxe.c PvUefiVariableLockRegister :67-75 -> PvUefiRegisterLockedVariable). This is GCE's
substitute for upstream edk2's firmware-enforced variable lock (EDKII_VARIABLE_LOCK_PROTOCOL /
VariablePolicy): a firmware component asks that a (Name,Guid) variable be made immutable.

**Finding (Review): the lock is enforced by the untrusted host, so it is not a security guarantee on a
confidential guest.** Upstream variable-locking is enforced inside the trusted variable driver; here the
request is sent over PvUefi (selector 0xc) to the host, and the variable store itself is host-served
(B13). So a firmware/driver caller that "locks" a variable is relying on the untrusted hypervisor to
honor it -- the host can ignore the lock, allow writes, or serve different values. The mechanism looks
like an integrity control but provides none against a malicious host. This extends B13 (Secure Boot /
variables host-delegated) to the variable-lock API specifically. Not memory-unsafe; it is a
trust-model gap. (Observed: no in-tree caller actually invokes the lock protocol beyond exposing it;
PvUefiRuntimeCommit :82-93 is a separate state-gate returning WRITE_PROTECTED/NOT_READY, unrelated.)
No reference to selectors 0x9/0xa crossed this path.

================================================================================================
## (0) SetMode  -- guest->host lifecycle marker; clean
Wrapper PvUefiSetMode (:1099-1121). Field: SetMode.Mode +0x10 UINT64, guest->host. Status back, no host
buffer. Observed Mode values (callers): 1 = PlatformPei end-of-init (Platform.c:409, G40); 2 = PlatformDxe
(Platform.c:955); 3 = ReadyToBoot (PvUefiRuntimeDxe PvUefiReadyToBootHandler); 5 = ExitBootServices
(PvUefiExitBootServicesHandler). I.e. the guest announces its boot stage to the host. Mode 4 not observed
(reserved/host-side, like the 0x9/0xa selector gap). No host data trusted back. The host may gate/stall on
the stage (cf. port-0x504 boot steering), but that is host behaviour, not a guest OOB/trust-return issue.
Clean.

## (3) SetVariable  -- write path; bounded; clean
Wrapper PvUefiSetVariable (:~946-972). Reuses GetVariable union: VariableName[0x80] (StrnCpyS 0x7f) +0x10,
VendorGuid, Attributes, DataSize, Data[0x14480]. All guest->host. Guard: `if (DataSize >=
PvUefiMaxDataSize()) return EFI_INVALID_PARAMETER;` (:949). PvUefiMaxDataSize() (:227) returns 0x1447c /
0x447c / 0x2f7c per feature bits 16/17; all < the Data[] field 0x14480, so `CopyMem (...Data, Data,
DataSize)` is bounded. Status back; nothing host-written copied back. Confirms the earlier "write-side
bounded by caller sizes" note. Clean. (Note: guest-supplied values go to the host, which owns the store
-- B13; that is the existing host-trust posture, not a new issue.)

## (5) LogModuleLoadEvent  -- telemetry; clean
Wrapper PvUefiLogModuleLoadEvent (:1406-1426). Fields: LogModuleLoad.Name[0x200] (AsciiStrnCpyS bounded to
sizeof-1 = 0x1ff) +0x10, Address UINT64 +0x210. Guest->host only (G42/G43: module name + load base to the
host). Status back, no host return trusted. Clean.

## (6) AuthenticodeVerify  -- crypto-to-host; verdict only; clean
Wrapper PvUefiAuthenticodeVerify (:1177-1216, PVUEFI_INSTANCE_CRYPT). Fields (:71-79): AuthData/DataSize,
TrustedCert/CertSize, ImageHash/HashSize each staged via AllocateAndCopyToSharedPages (host READS from
shared pages), Time (EFI_TIME, guest clock) +0x40. All guest->host. PvUefiCall (:1209), then
FreeSharedPages x3 (:1211-1213) and `return (EFI_STATUS)mRequest.Header.RequestSize` (:1215). **No
host-written buffer, no return size/pointer field** (unlike Pkcs7GetSigners there is no BufferSize). The
host returns the verdict only (status) -- and the host decides pass/fail (B13). No OOB; no host-controlled
return size/pointer. Clean (the verdict-is-host-decided risk is the existing B13 critical, not new here).

## (0xb) LogBootInfo  -- telemetry; clean
Wrapper PvUefiLogBootInfo (seen earlier, :~1360-1390). Fields (:94-97): LogBootInfo.Code +0x10 UINT64,
Value +0x18 UINT64. Guest->host only (boot events; event 0 = unable-to-boot per G24 rev5, 1/2 = Bm
LoadImage/StartImage, 3 = AmdSevDxe). Status back, no host return. Clean.

================================================================================================
## Roll-up (lane4 calls)
| call | dir | host-written-back? | OOB (F1/F2 class)? | note |
|------|-----|--------------------|--------------------|------|
| 0 SetMode | guest->host | no | no | boot-stage marker (1/2/3/5) |
| 3 SetVariable | guest->host | no | no | DataSize < MaxDataSize < Data[] -> bounded |
| 5 LogModuleLoadEvent | guest->host | no | no | telemetry (G42/43), Name bounded |
| 6 AuthenticodeVerify | guest->host | no | no | verdict-only; host decides (B13) |
| 7 Pkcs7GetSigners | guest<->host | yes (cert data) | **no** | copy bounded by caller size, not host BufferSize |
| 0xb LogBootInfo | guest->host | no | no | telemetry |
| 0xc RegisterLockedVariable | guest->host | no | no | **Review: lock host-enforced, no guarantee (B13)** |

Findings for lane2: (A) RegisterLockedVariable(0xc) = Review host-trust gap (host-enforced variable lock,
no integrity guarantee on a confidential guest). (B) Pkcs7GetSigners(7) = NOT a HIGH; the F1-shaped
BufferSize is defused by the wrapper bounding the copy to the caller's own size - worth stating explicitly
in the spec as the counter-example to F1/F2. No memory-safety OOB in any of the seven. verified from
source; image footing not separately pulled this pass (wrappers are reproduced PvUefiLib; flag if you want
a specific one checked against image bytes).
