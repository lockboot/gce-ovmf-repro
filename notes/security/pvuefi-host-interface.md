# The PvUefi host/guest interface (GCE Confidential VM firmware)

A reconstructed specification of the paravirtual UEFI interface GCE's Confidential-VM firmware uses to
talk to the hypervisor, and of exactly how the firmware uses it.

## 0. Status, provenance, and why this is trustworthy

GCE's "PvUefi" interface is undocumented and its source is unpublished. This specification is
reconstructed entirely from the shipped GCE TDX firmware binary by rebuilding it from readable source
until the build reproduces the image. As of this writing that reproduction is **complete**: the
from-source firmware volume hashes **identically** to Google's released image (104 modules byte-identical
in the assembled FV; the from-source `.fd`'s SHA-384 equals the digest Google's Confidential-Computing
TCB endorsement is signed over, verified end-to-end against Google's pinned root). Every field name and
offset below is ours (the wire format carries none), but the *bytes* they describe are Google's, proven
by that hash match.

Four small functions could not be made to compile byte-identically from our C; for those we ship a
byte-exact transcription of Google's own instructions and prove our readable C is functionally
equivalent to them (see `assembly-equivalence.md`). One of the four, `PvUefiPkcs7GetSigners`, is on this
interface (call 7); its equivalence is established there. So this spec describes shipped Google bytes
throughout, with a human-auditable C model beside every line.

## 1. Threat model and notation

The host (hypervisor/VMM) is **untrusted**. Under TDX/SEV-SNP the hardware keeps it out of guest memory,
but the guest reaches out to it over this interface for variables, Secure-Boot crypto, and telemetry.
Every value the host writes into the request block or returns over the channel is attacker-controlled.

Per-field trust direction:
- `G->H` — guest writes, host reads.
- `H->G` — host writes, guest reads. **These values are attacker-controlled on return.**

## 2. Transport and framing

**Register block.** 32-bit I/O ports at `PVUEFI_IO_BASE = 0xAD80 + 4*Reg`:
- Reg 0 — request physical address (low) / handshake; the guest writes the request PA and spins reading
  Reg 0 for completion.
- Reg 3 — negotiated feature word (see §4).
- Reg 4 / port `0xAD90` — presence magic (`0x1C2198CB`) and the runtime stream trigger.

**Request block.** `PVUEFI_REQUEST`, a fixed `0x145b0`-byte structure:
`{ UINT32 Version; UINT32 Call; UINT64 RequestSize }` header + a union of per-call structures (else an
opaque `Raw[0x145a0]`). `Version` is 1. `Call` is the selector (§3). `RequestSize` is **overloaded**:
the request size on the way in, and the returned `EFI_STATUS` on the way back. Each call first
zero-fills the whole block, sets `Version`/`Call`, and sets `RequestSize = EFI_UNSUPPORTED`.

**Guard pages.** The request block is bracketed by 4 KiB guard pages on each side, so a host over-read or
over-write of the page-rounded exposed range hits an unmapped guest page rather than live `.data`. This
blunts *linear* overreads past the block; it does **not** bound an in-struct access a call makes using a
host-controlled offset/length that stays within the `0x145b0` block or that indexes a caller buffer
(the F1/F2 class in §6).

**Transports** (the request content is identical across all three; only the delivery differs, and the
host sees the contents in every case — this is transport, not confidentiality):
- **Boot-time, non-confidential** — the request is serviced in place.
- **Confidential (SEV/TDX), boot-time** — the request is staged into a fixed shared region
  (`PcdOvmfPvUefiSharedMemBase`, the 0x1600000 window that `PlatformPei` publishes and `DxeIpl` maps
  shared next to the GHCB: SEV C-bit cleared / TDX shared-bit set) before the host reads it. Crypto
  input buffers are separately copied into freshly allocated shared pages and copied back bounded by the
  caller's original size.
- **Runtime (post-`SetVirtualAddressMap`)** — a module-global flips the path to a streaming variant:
  on TDX the request/response ride the XMM registers of a `TDVMCALL`; on SEV they cross port `0xAD90`.
  The consumption logic is identical, so the memory-safety findings below also fire here, in the OS
  kernel's address space (§6, F1).

## 3. Call table

Eleven selectors are issued by the guest, each through one typed wrapper. **Selectors `0x9` and `0xa`
are absent from the guest** (see §7).

| Sel | Name | Direction summary | Memory-safety | Trust note |
|----:|------|-------------------|---------------|-----------|
| 0 | SetMode | G->H | clean | boot-stage marker |
| 1 | GetVariable | G->H + H->G data | **F1 (HIGH-class)** | host serves variables |
| 2 | GetNextVariableName | G->H + H->G name | **F4 (MED)** | host serves variables |
| 3 | SetVariable | G->H | clean (bounded) | host owns the store |
| 4 | QueryVariableInfo | G->H + H->G sizes | F6 (low) | host reports storage |
| 5 | LogModuleLoadEvent | G->H | clean | telemetry |
| 6 | AuthenticodeVerify | G->H | clean | **verdict host-decided (B13)** |
| 7 | Pkcs7GetSigners | G<->H | **safe** (counter-example) | cert data host-chosen (B13) |
| 8 | X509GetTbsCert | G->H + H->G ptr/size | **F2 (HIGH, consumed in-guest)** | B13 |
| 0xb | LogBootInfo | G->H | clean | telemetry |
| 0xc | RegisterLockedVariable | G->H | clean | **host-enforced "lock" (B13)** |

## 4. Feature word (Reg 3)

Negotiated once at init and masked to `0x3F0000`. Each bit is **host-asserted**, so the host chooses
which optional guest behaviours run. Known consumers: the per-call maximum data size
(`PvUefiMaxDataSize()` returns 0x1447c / 0x447c / 0x2f7c by feature bits, all `< 0x14480`); a
"known APIC IDs" capability; and the G38 shim-fallback-emulation bit. A full bit map is not yet
recovered (a known unknown, §7). Because the host owns the channel regardless, the feature word grants
it no capability it does not already have; it is documented for completeness.

## 5. Per-call specification (and how the firmware uses each)

Field offsets are within the request union. "Uses" describes the guest consumer(s).

**SetMode (0)** — `{UINT64 Mode}` G->H. The firmware announces its boot stage to the host:
Mode 1 = end of PEI, 2 = PlatformDxe, 3 = ReadyToBoot, 5 = ExitBootServices (Mode 4 unused/reserved).
Status back, no host data trusted. The host may stall on a stage (observed boot-steering via port 0x504),
but that is host behaviour, not a guest trust-return. Clean.

**GetVariable (1)** — `{CHAR16 VariableName[0x80] G->H; EFI_GUID VendorGuid G->H; UINT32 Attributes
H->G; UINTN DataSize H->G; UINT8 Data[0x14480] H->G}`. The firmware's entire UEFI variable *read* path
(PEI `PvUefiPei`, and at runtime the OS's `gRT->GetVariable`). The guest copies `DataSize` bytes out of
the fixed `Data[0x14480]` array into the caller's buffer. **F1 (§6).**

**GetNextVariableName (2)** — `{UINTN NameSize G<->H; CHAR16 VariableName[0x80] H->G; EFI_GUID VendorGuid
H->G}`. Variable enumeration. The guest takes `StrLen` of the host-written name. **F4 (§6).**

**SetVariable (3)** — reuses the GetVariable layout, all G->H. The variable *write* path. Guarded
`if (DataSize >= PvUefiMaxDataSize()) return EFI_INVALID_PARAMETER;`, and the max is `< 0x14480`, so the
`CopyMem` into the request is bounded. Nothing host-written is copied back. Clean. (The host owns the
store — B13 — but that is the trust posture, not a memory issue.)

**QueryVariableInfo (4)** — `{UINT32 Attributes G->H; UINT64 Maximum/Remaining/MaximumVariableSize
H->G}`. The three host-returned sizes are passed to the caller; only `MaximumVariableSize` is capped.
**F6 (§6):** a lying host misreports storage; no memory-safety impact.

**LogModuleLoadEvent (5)** — `{CHAR8 Name[0x200] (AsciiStrnCpyS-bounded) G->H; UINT64 Address G->H}`.
Pure telemetry: module name + load base to the host. Clean.

**AuthenticodeVerify (6)** — `{VOID *AuthData; UINTN DataSize; VOID *TrustedCert; UINTN CertSize;
VOID *ImageHash; UINTN HashSize; EFI_TIME Time}`, all G->H (three buffers staged to shared pages; the
guest clock is sent). **The host returns the verdict (status) only — no size/pointer field.** Used by
`DxeImageVerificationLib` at signed-image load for the PE Authenticode decision. The host decides
pass/fail (B13). No OOB. Clean (memory-safety).

**Pkcs7GetSigners (7)** — `{VOID *P7Data; UINTN P7Length; VOID *CertStack; UINTN BufferSize; VOID
*TrustedCert; UINTN CertSize}`. `BufferSize`/`CertSize` are the caller's sizes in, host sizes back. Used
for db/dbx signer extraction during Secure Boot. **This is the explicit counter-example to F1/F2 and is
SAFE:** the wrapper snapshots the caller's `*StackLength`/`*CertLength`; the copy-back
`CopyFromSharedPages` uses *those* lengths (verified in the shipped bytes at image 0x73c7, which read
`*StackLength`), never the host-returned `BufferSize`; and the host `BufferSize` flows only into an
`ASSERT` (present in the shipped DEBUG build at 0x73a1–0x73c2, driving a host-triggerable `DebugAssert`
on mismatch but never the copy length). Returned cert *content* is host-chosen (B13) but length-safe.
This is the shipped function whose readable C we prove equivalent in `assembly-equivalence.md`.

**X509GetTbsCert (8)** — `{VOID *Cert G->H; UINTN CertSize G->H; VOID *TbsCert H->G; UINTN TbsCertSize
H->G}`. The guest sets `*TBSCert = Cert + (host.TbsCert - CertShared)` and `*TBSCertSize =
host.TbsCertSize` with no bound of the host offset+size against `CertSize`. **F2 (§6).** The only live
consumer is `DxeImageVerificationLib`, which hashes the returned TBS bytes with *local* BoringSSL (the
bytes are never staged back to the host), so the realized capability is a boot-time crash/DoS plus a
dbx-membership oracle, not a bulk read by the host.

**LogBootInfo (0xb)** — `{UINT64 Code; UINT64 Value}` G->H. Telemetry (boot events: unable-to-boot,
LoadImage/StartImage, AmdSevDxe). Clean.

**RegisterLockedVariable (0xc)** — `{CHAR16 VariableName[0x80] (StrnCpyS 0x7f) G->H; EFI_GUID VendorGuid
G->H}`. The single method of GCE's `PVUEFI_VARIABLE_LOCK_PROTOCOL` — its substitute for upstream edk2's
firmware-enforced variable lock. Memory-safe (no host buffer back), **but** the lock request is sent to
the untrusted host and the variable store is host-served, so "locking" relies on the hypervisor to
honour it. It presents as an integrity control and provides none against a malicious host (extends B13).

## 6. Security findings

| ID | Sev | Call | Summary |
|----|-----|------|---------|
| F1 | HIGH (runtime) / MED (boot) | GetVariable(1) | Copies a host-chosen `DataSize` out of the fixed `Data[0x14480]`, bounded only by the *caller's* buffer, never by the source array or `MaxDataSize`. Via the standard two-call GetVariable pattern a host returning an oversized `DataSize` drives an out-of-bounds read; after `SetVirtualAddressMap` the caller is the OS kernel's `GetVariable`, so it discloses memory to the guest **OS**. |
| F2 | HIGH (in-guest) | X509GetTbsCert(8) | Trusts a host pointer-offset + size with no bound against `CertSize` → arbitrary-address, arbitrary-length firmware read. Consumed by local SHA (not staged to host) → boot-time crash/DoS + dbx-membership oracle, not a host bulk read. |
| F4 | MED | GetNextVariableName(2) | `StrLen` over a host-written `VariableName[0x80]` with no guaranteed terminator → OOB read past the field (bounded by the guard page). |
| F6 | LOW | QueryVariableInfo(4) | Host storage figures passed through unchecked (misreport; no memory-safety impact). |
| B13 | design/CRITICAL | 6, 7, 8, variables, 0xc | **Secure Boot and the variable store are delegated to the untrusted host.** The guest performs no independent asymmetric check (`Pkcs7Verify`/`X509VerifyCert` are stubbed `ASSERT(FALSE)`); it sends data to the host and uses the host's verdict. So the host decides what passes Secure Boot and what the variables contain. **Crucially the host controls the verdict but not the measurement:** every image that loads is measured into RTMR by an independent local-SHA `Security2` handler (measure==execute, append-only, no TOCTOU), so a relying party that replays the measurement log sees exactly what ran. B13 is Secure-Boot *policy* theater, not a path to unmeasured code. |

Two interface-wide bounds from the full 11-call review: **no call copies host-chosen arbitrary guest
memory back to the host** (staged crypto buffers are caller-sized), and **no memory-write or
code-execution primitive exists through the interface** (the calls are read or telemetry). The interface
risk is firmware/OS *disclosure* and *denial of service*, not a host bulk-read of guest memory and not
host code execution in the firmware.

`Pkcs7GetSigners(7)` has the identical wire shape to F1 but is SAFE (§5), which is the proof that GCE
*can* bound correctly and that F1/F2 are genuine omissions rather than a uniform design choice.

## 7. Known unknowns

- **Selectors `0x9` and `0xa` are absent from the guest.** The guest firmware issues exactly the eleven
  selectors above; nothing emits 0x9 or 0xa. The host ABI's number space nonetheless skips these two
  slots, so they are host-side-only capabilities, deprecated, or reserved — invisible to a guest-only
  reconstruction. `SetMode`'s unused Mode value 4 is the same reserved-slot pattern in a different enum.
  This is a gap in the guest's view of the boundary, not proof the host lacks those calls.
- **Feature-word (Reg 3) bit map** — which optional behaviour each host-asserted bit gates (§4).

## 8. How to reproduce / audit

The readable firmware source that implements every wrapper above is `GooglePkg/Library/PvUefiLib/
PvUefiLib.c` (plus the PEI/runtime consumers `PvUefiPei`, `PvUefiRuntimeDxe`, and the Secure-Boot
consumer via `SecurityStubDxe`/`DxeImageVerificationLib`). It builds to a firmware volume that
hash-matches Google's endorsed image; the only hand-assembly on this interface is `PvUefiPkcs7GetSigners`
(call 7), proven functionally equivalent to its readable C in `assembly-equivalence.md`. A reviewer can
therefore read the C as a faithful model of the shipped, Google-signed bytes.
