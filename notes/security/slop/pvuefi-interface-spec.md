# PvUefi host/guest interface: reconstructed specification

NOT COMMITTED (security hold; gitignored notes/security/). Status: this is the only structural
description of GCE's PvUefi paravirtual UEFI host interface that exists in the public record -- the
interface is undocumented and its source is unpublished (see [[pvuefi-not-public]]; only Dionna Glaze's
"Transparency has value" names it, and gce-tcb-verifier pins the firmware *measurement*, not its
semantics). Everything here is reconstructed from the shipped GCE TDX binary via the from-source
rebuild in `edk2/GooglePkg/Library/PvUefiLib/PvUefiLib.c` (G21-G23). Field names/offsets are ours.

**Threat model.** The host (hypervisor/VMM) is UNTRUSTED. Every value the host writes into the request
block or returns over the channel is attacker-controlled. "Trust direction" per field below: `G->H` =
guest writes, host reads; `H->G` = host writes, guest reads (ATTACKER-CONTROLLED on return).

## 1. Transport & framing (lane2-owned)

**Register block.** 32-bit I/O ports at `PVUEFI_IO_BASE 0xAD80 + 4*Reg` (`:19-21`). Reg 0 = request PA
low/handshake; Reg 3 = negotiated feature word; Reg 4 / port `0xAD90` = presence magic (`0x1C2198CB`)
and the runtime stream trigger. Helpers: PvUefiWrite/Read (`:138/:163`), ReadMagic/WriteMagic
(`:171/:178`), IsPresent (`:185`), ReadFeatures/WriteFeatures/NegotiateFeatures (`:192/:199/:206`).

**Feature word (Reg 3).** Negotiated at init; gates optional behaviours. Known consumers:
PvUefiSnpKnownApicIdsSupported (`:219`), PvUefiMaxDataSize (`:227`), PvUefiQueryFallbackEmulation
(`:1388`, the G38 shim-fallback feature bit). Each feature bit is host-asserted -> the host chooses
which optional paths the guest takes. TODO: full bit map.

**Request block.** `PVUEFI_REQUEST_V1`, exactly `0x145b0` bytes: `PVUEFI_REQUEST_HEADER {UINT32 Version;
UINT32 Call; UINT64 RequestSize}` + a `union u` (per-call structs, else `Raw[0x145a0]`). `RequestSize`
is overloaded: request size on the way in, EFI_STATUS back from the host on return (`:43`). The block
`mRequest` is bracketed by 4 KiB guard pages each side (`mRequestBlock`, `:109-113`) so a host
over-read/-write of the page-rounded exposed range hits an unmapped guard rather than live `.data`.

**Transports** (selected in PvUefiCall, `:531`; staging PvUefiPlaceRequest/RetrieveRequest `:494/:513`):
- Boot-time, non-confidential: request serviced in place; `mRequestPa` defaults to `&mRequest`.
- Confidential (SEV/TDX) boot-time: request staged to the fixed shared region
  `mRequestSharedPA`/`VA` (`PcdOvmfPvUefiSharedMemBase`, the 0x1600000 region) before the host reads it.
- Runtime (post-SetVirtualAddressMap): `mPvUefiGoneVirtual` (`:122/:261`) flips to the streaming path
  PvUefiPortIOCall (`:380`) -> on TDX the request/response ride the XMM registers of a TDVMCALL
  (PvUefiStreamOut/StreamIn `:290/:330`, `TdVmCallStreamGce`), on SEV they cross port `0xAD90`. The
  host still sees the contents; this is transport, not confidentiality.

**Guard-page caveat.** The guard pages blunt small linear overreads past `mRequest`, but do NOT bound an
in-struct read a call performs using a host-controlled offset/length that stays within the 0x145b0 block
or indexes a caller buffer (that is the F1/F2 class below).

## 2. Call table

| Sel | Name | Wrapper (fn:line) | Owner | Review status |
|-----|------|-------------------|-------|---------------|
| 0 | SetMode | PvUefiSetMode `:1099` | lane4 | reviewed -- clean (G->H boot-stage marker) |
| 1 | GetVariable | PvUefiGetVariable `:848` | lane2 | reviewed -- **F1 HIGH** |
| 2 | GetNextVariableName | PvUefiGetNextVariableName `:970` | lane2 | reviewed -- **F4 MED** |
| 3 | SetVariable | PvUefiSetVariable `:926` | lane4 | reviewed -- clean (write bounded by MaxDataSize) |
| 4 | QueryVariableInfo | PvUefiQueryVariableInfo `:1030` | lane2 | reviewed -- F6 low |
| 5 | LogModuleLoadEvent | PvUefiLogModuleLoadEvent `:1406` | lane4 | reviewed -- clean (telemetry) |
| 6 | AuthenticodeVerify | PvUefiAuthenticodeVerify `:1179` | lane4 | reviewed -- clean (verdict only; B13) |
| 7 | Pkcs7GetSigners | PvUefiPkcs7GetSigners `:1220` | lane4 | reviewed -- **SAFE** (F1-shape defused; counter-example) |
| 8 | X509GetTbsCert | PvUefiX509GetTbsCert `:1310` | lane2 | reviewed -- **F2 HIGH** |
| **0x9** | **(absent)** | -- | -- | **GAP -- known-unknown (see 4)** |
| **0xa** | **(absent)** | -- | -- | **GAP -- known-unknown (see 4)** |
| 0xb | LogBootInfo | PvUefiLogBootInfo `:1362` | lane4 | reviewed -- clean (telemetry) |
| 0xc | RegisterLockedVariable | PvUefiRegisterLockedVariable `:1074` | lane4 | reviewed -- **Review (host-trust; extends B13)** |

## 3. Per-call detail

### 3.1 lane2-owned (reviewed)
**GetVariable (1)** -- req `GetVariable{CHAR16 VariableName[0x80] G->H; EFI_GUID VendorGuid G->H; UINT32
Attributes H->G; UINTN DataSize H->G; UINT8 Data[0x14480] H->G}`. **F1 (HIGH):** the guest copies the
host-returned `DataSize` out of the fixed `Data[0x14480]` bounded only by the *caller's* buffer, not by
the source array or MaxDataSize (PvUefiPei `sub_89cb7d`, `cmpq` at 0x89971f, no 0x14480 bound) -> a host
that returns an oversized `DataSize` drives an OOB read in OS context at runtime. Image-verified.

**GetNextVariableName (2)** -- req `GetNextVariableName{UINTN NameSize G->H/H->G; CHAR16
VariableName[0x80] H->G; EFI_GUID VendorGuid H->G}`. **F4 (MED):** guest takes `StrLen` of the
host-written 0x80-CHAR16 name with no guaranteed terminator (`sub_89cd59`) -> host that omits a NUL
reads past the field. Over-read bounded by the guard page.

**QueryVariableInfo (4)** -- req `QueryVariableInfo{UINT32 Attributes G->H; UINT64 Max/Remaining/
MaxVariableSize H->G}`. **F6 (low):** the three host-returned sizes are passed through to the caller
unchecked; informational, no memory-safety impact, but a lying host misreports storage.

**X509GetTbsCert (8)** -- req `X509GetTbsCert{VOID *Cert G->H; UINTN CertSize G->H; VOID *TbsCert H->G;
UINTN TbsCertSize H->G}`. **F2:** guest sets `*TBSCert = Cert + (host.TbsCert - CertShared)` and
`*TBSCertSize = host.TbsCertSize` with NO bound of host offset+size against CertSize (image
SecurityStubDxe 0x7462..0x7528, no cmp) -> host-controlled ptr/length: an arbitrary-address firmware
read. Consumer trace (TASK F, finding-F2-x509-tbscert.md): the ONLY live consumer is
DxeImageVerificationLib (signed-image load, Secure Boot on); it hashes the TBS bytes with LOCAL BoringSSL
(no hash selector in PvUefi; only the Pk funcs delegate), so the bytes are never staged to the host.
Realized capability = boot-time crash/DoS + a dbx-membership oracle useless for exfiltration, on top of
host-controlled Secure Boot (B13). **Review, NOT bulk host read / not Critical** (would be Critical only
if a live consumer hashed via host-delegated SHA; none exists).

### 3.2 lane4-owned (TASK E -- reviewed, source; detail in pvuefi-call-review-E.md)
- **SetMode (0)** -- req `SetMode{UINT64 Mode}`, G->H only, no host return. Boot-stage marker:
  Mode 1 = PEI-end (G40), 2 = PlatformDxe, 3 = ReadyToBoot, 5 = ExitBootServices. **Mode 4 is reserved /
  host-side** -- another number-space gap like 0x9/0xa (see 4). CLEAN.
- **SetVariable (3)** -- write path. `DataSize` gated `>= PvUefiMaxDataSize()` (`:949`; Max =
  0x1447c/0x447c/0x2f7c, all < `Data[0x14480]`) so the `CopyMem` is bounded; nothing host-written back.
  Confirms the "write-side bounded by caller sizes" expectation. CLEAN.
- **LogModuleLoadEvent (5)** -- req `LogModuleLoad{CHAR8 Name[0x200] (AsciiStrnCpyS-bounded); UINT64
  Address}`. Pure G->H telemetry (G42/G43), no host return. CLEAN.
- **AuthenticodeVerify (6)** -- req `AuthenticodeVerify{VOID *AuthData; UINTN DataSize; VOID *TrustedCert;
  UINTN CertSize; VOID *ImageHash; UINTN HashSize; EFI_TIME Time}` (3 buffers staged to shared pages,
  host reads; guest clock). **Verdict (status) ONLY back -- no return size/pointer field** (contrast
  Pkcs7). Host decides the verdict (B13). No OOB. CLEAN (memory-safety); trust = B13.
- **Pkcs7GetSigners (7)** -- req `Pkcs7GetSigners{VOID *P7Data; UINTN P7Length; VOID *CertStack; UINTN
  BufferSize (in: caller size / back: host size); VOID *TrustedCert; UINTN CertSize}`. **SAFE -- the
  explicit counter-example to F1/F2.** The `BufferSize+0x28` wire field is the F1 shape, but the wrapper
  (`:1218-1306`) defuses it: it snapshots `StackIn=*StackLength`/`CertIn=*CertLength` (`:1237-38`); the
  host-returned `BufferSize` is read ONLY into a DEBUG ASSERT (`:1293-94`, compiled out in RELEASE); the
  copy-back `CopyFromSharedPages` uses the *caller's* `*StackLength`/`*CertLength`, never overwritten by
  the host (`:1295-96`), and the source shared buffers are sized `StackIn`/`CertIn`. So the host-returned
  size never drives a copy and is never propagated. Returned cert DATA is host-controlled (expected,
  B13) but length-safe. Contrast F1/F2 where the host size IS the copy length.
- **LogBootInfo (0xb)** -- req `LogBootInfo{UINT64 Code; UINT64 Value}`. G->H telemetry, no host return.
  CLEAN.
- **RegisterLockedVariable (0xc)** -- req `{CHAR16 VariableName[0x80] StrnCpyS 0x7f; EFI_GUID VendorGuid}`
  G->H, status back, no host buffer -> memory-safe. But it is the single method of GCE's
  `PVUEFI_VARIABLE_LOCK_PROTOCOL` (`GooglePkg.dec:27`; `PvUefiRuntimeDxe.c:67-75`) -- GCE's substitute
  for upstream's firmware-enforced `EDKII_VARIABLE_LOCK` / VariablePolicy. The lock request is sent over
  selector 0xc to the UNTRUSTED HOST, and the variable store is host-served (B13). So "locking" a
  variable relies on the hypervisor to honour it: the host can ignore the lock, allow writes, or serve
  different values. **Review (host-trust): presents as an integrity control, provides none against a
  malicious host on a confidential guest. Extends B13 to the variable-lock API.**

## 4. Known unknowns
- **Selectors 0x9 and 0xa are absent from the guest.** The guest firmware issues exactly the 11 enum
  selectors (0-8, 0xb, 0xc), each via a typed wrapper (`:881`-`:1413`); grep confirms NO guest caller
  emits 0x9 or 0xa. The host ABI's number space nonetheless skips these two slots. They are therefore
  host-side-only capabilities, deprecated calls, or reserved -- and INVISIBLE to a guest-only
  reconstruction. We cannot say what they do without the host side. Flagged: if any lane finds a string,
  dead stub, or image reference to selector 9/0xa, record it here. This is a gap in the guest's view of
  the trust boundary, not proof the host lacks those calls. **Related:** SetMode's Mode value 4 is
  likewise unused/reserved (used values 1,2,3,5) -- the same reserved-slot pattern in a different enum.
- Full feature-bit (Reg 3) map: which optional guest behaviours each host-asserted bit gates.
- Image footing for the lane4 calls (0/3/5/6/7/0xb/0xc) is reproduced-wrapper source, not separately
  diffed against image bytes; pull a specific one if a finding needs hardening.

## 5. Findings roll-up (review complete for all 11 guest calls)
**Memory-safety (host-controlled-return OOB class):** F1 GetVariable(1) HIGH-class (firmware->OS
disclosure via two-call pattern); F2 X509GetTbsCert(8) arbitrary-address read but **Review** -- consumed
in-guest by local SHA (TASK F), so crash/DoS + useless oracle, not a bulk host read; F4
GetNextVariableName(2) MED. No call returns host-chosen arbitrary guest memory TO the host (staged
buffers caller-sized). **No new OOB in the other eight calls.**
Pkcs7GetSigners(7) has the same wire shape as F1 but is SAFE (host-returned size goes only to a
RELEASE-compiled-out ASSERT; copy-back uses caller sizes) -- the explicit counter-example showing GCE
*can* bound correctly, which sharpens F1/F2 as genuine omissions rather than a uniform design choice.
**Write-side (G->H) calls** (SetVariable 3, SetMode 0, LogModuleLoadEvent 5, LogBootInfo 0xb,
AuthenticodeVerify 6) all bounded by caller/fixed sizes, no host data copied past a bound.
**Host-trust (not memory-safety):** B13 -- Secure Boot fully delegated (AuthenticodeVerify 6 / Pkcs7 7 /
X509 8 send data to the host and trust its verdict). **NEW: RegisterLockedVariable(0xc)** extends B13 --
GCE's variable-lock API routes the lock to the untrusted host, so it provides no integrity on a
confidential guest (Review). F6 QueryVariableInfo(4) low -- host-reported sizes passed through unchecked.
