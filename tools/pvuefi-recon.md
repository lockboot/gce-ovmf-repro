# PvUefiLib reconstruction notes (G21/G22/G23)

Working notes for reconstructing GCE's `PvUefiLib` + `PvUefiPei` + `PvUefiRuntimeDxe` from source.
Starting outline: `PVUEFI.md` (what it is, who links it, the function table). This file is the
per-function decode as it's pinned down. Source: `modules/tdx/PvUefiPei.{efi,txt}` (BN HLIL), ASSERT
file:line, strings. Companion method/playbook: `tools/reconstruct-module.md` (byte-matching levers).
Branch: `pvuefi-repro` off goog-repro `a0bc8d210b`. Integrator: the OVMF-build session.

## Transport (CONFIRMED from PvUefiPei HLIL)

Register block: I/O ports **0xAD80 + 4*Reg**, 32-bit. Under TDX these IoRead32/IoWrite32 go through the
TDX IoLib path so the host sees every access.
- `PvUefiRead(Reg)`  = sub_89c32d = `IoRead32 ((Reg << 2) + 0xAD80)`.
- `PvUefiWrite(Reg, Data)` = sub_89c2d9 = `IoWrite32 ((Reg << 2) + 0xAD80, Data)`.

`PvUefiCall()` = sub_89c881:
- `mRequest` (the PVUEFI_REQUEST_V1 buffer) = global `data_89f1a0`; copy size **0x145b0 bytes (83376)**
  = sizeof(PVUEFI_REQUEST_V1). Bounded by FixedAtBuild `PcdOvmfPvUefiSharedMemSize` (assert in InitRequest).
- Predicate `sub_89cf0c()` selects the path:
  - ==0 FIXED path: request-PA global `data_89e190` defaults to **hardcoded 0x1600000** (assert
    PvUefiLib.c:0x1f7=503); `CopyMem(0x1600000, &mRequest, 0x145b0)`; `PvUefiWrite(0, 0x1600000)`; poll
    `PvUefiRead(0) & 3` while ==2 (busy); `CopyMem(&mRequest, 0x1600000, 0x145b0)` response back
    (assert PvUefiLib.c:0x20c=524). VA used for the copy is `data_8b4750`.
  - !=0 SHARED path: request-PA = `mRequestSharedPA` (`data_89e188`), `mRequestSharedVA` allocated via
    AllocateSharedPages + MemEncrypt SetMemorySharedOrPrivate; no copy-back (host writes in place).
- `PvUefiWrite(0, RequestPA)` kicks the call; `PvUefiRead(0) & 3` status (2 = busy).

Globals: data_89f1a0 mRequest; data_89e190 fixed request PA (0x1600000); data_8b4750 fixed request VA;
data_89e188 mRequestSharedPA; (mRequestSharedVA nearby). data_89e198 = feature word (PortIO sizes).

## Tokens 6/7 = PvUefi fixed request region (CONFIRMED, owned by the OVMF-build session)

PvUefiLib does NOT PcdGet them. They are the fixed request region: PlatformPei sets base=0x1600000
(token 6) and size=0x20000 / 128 KiB (token 7) via PcdSet64S at two sites (AmdSev.c SEV path right after
the GHCB tokens 3/4; IntelTdx.c TDX path), each with ASSERT_RETURN_ERROR. DxeIpl reads 3/4/6/7 together
and maps them shared. Size 0x20000 covers the 0x145b0 request. The peer renames them
PcdPvUefiRequestBase/PcdPvUefiRequestSize (same sort slot) + lists PlatformPei.inf as producer, as a B7
follow-up on goog-repro; I rebase pvuefi-repro onto the new tip afterward. NOT my scope: PCDs,
PlatformPei, DxeIpl are the OVMF-build session's (GCE patches of those modules).

## Variable calls (PvUefiRuntimeDxe) + request block layout (partial)

The request block is a fixed global `mRequest` (PvUefiRuntimeDxe data_40a0f8..). GetVariable path
(sub_404e73 = PvUefiGetVariable) maps it:
- +0x00 data_40a0f8 : status/result (read back after the call = EFI_STATUS)
- +0x08 data_40a100 : Name  CHAR16[0x40] (0x80 bytes) -- StrnCpyS(name, 0x80, VariableName, 0x7f)
- +0x108 data_40a200: VendorGuid (EFI_GUID, 16B)
- +0x118 data_40a210: Attributes (UINT32)
- +0x120 data_40a218: DataSize (UINTN)
- +0x128 data_40a220: Data[] (payload, capped to max from sub_404c21())
Call sets code via sub_404c45(1) (GetVariable = PVUEFI_CALL 1?) then invokes sub_404a42 (the
PvUefiCall wrapper). Clamps DataSize to a max ("Changing data size to maximun size: %d").

Signatures recovered so far (for PvUefiLib.h -> unblocks peer B13; ABI TBD, likely EFIAPI):
- EFI_STATUS PvUefiGetVariable (CHAR16 *Name, EFI_GUID *Guid, UINT32 *Attributes, UINTN *DataSize, VOID *Data)
- EFI_STATUS PvUefiSetVariable (CHAR16 *Name, EFI_GUID *Guid, UINT32 Attributes, UINTN DataSize, VOID *Data)  [sub_4051e2]
- EFI_STATUS PvUefiGetNextVariableName (UINTN *NameSize, CHAR16 *Name, EFI_GUID *Guid)  [sub_40504f]
- EFI_STATUS PvUefiQueryVariableInfo (UINT32 Attributes, UINT64 *MaxStorage, UINT64 *RemainingStorage, UINT64 *MaxSize)  [sub_40532c]
  (full variable API = the standard EFI variable services; PvUefiRuntimeDxe installs the arch protocols and forwards.)

Crypto (SecurityStubDxe; what the peer's B13 BaseCryptLib must call). Each copies its input buffers into
the request via a helper sub_406ceb(size, ptr) [= stage buffer -> request], sets the PVUEFI_CALL code,
invokes, reads status back. Arg roles from the marshalling:
- PvUefiPkcs7GetSigners  (sub_407174, 6 args): P7Data, P7Length, CertStack (UINT8**), StackLength (UINTN*),
  TrustedCert (UINT8**), CertLength (UINTN*) -> BOOLEAN. Request fields seen:
  mRequestWrapper.mRequestStruct.Pkcs7GetSigners.{BufferSize, CertSize} (asserts InitialBufferSize==... ,
  InitialCertSize==...). String: "CertBuffer and TrustedCert must both be NULL or set."
- PvUefiX509GetTbsCert    (sub_407462, 4 args): Cert, CertSize, TBSCert (UINT8**), TBSCertSize (UINTN*) -> BOOLEAN.
- PvUefiAuthenticodeVerify(sub_407002, 7 args, CALL code 6): three (ptr,size) input buffers staged in order
  AuthData+DataSize, TrustedCert+CertSize, ImageHash+HashSize; plus arg7 = CONST EFI_TIME *Time (16 bytes,
  copied inline into the request). CONFIRMED by peer: GCE BaseCryptLib AuthenticodeVerify (SecurityStubDxe
  sub_41152b, standard 6 args) calls gRT->GetTime(&Time,NULL) then PvUefiAuthenticodeVerify(...,&Time) -- the
  host checks cert validity against the guest clock. Prototype:
    EFI_STATUS EFIAPI PvUefiAuthenticodeVerify (CONST UINT8 *AuthData, UINTN DataSize, CONST UINT8 *TrustedCert,
      UINTN CertSize, CONST UINT8 *ImageHash, UINTN HashSize, CONST EFI_TIME *Time);
  Returns status (data_4192e8); BaseCryptLib logs "AuthenticodeVerify failed, Status = %r" on nonzero.

## TODO (derive next)
- PVUEFI_REQUEST_V1 layout: Header (RequestSize, call code / PVUEFI_CALL enum) + per-call union
  (variable get/set/next/query, Pkcs7GetSigners/X509GetTbsCert/AuthenticodeVerify, GetFirmwareInfo, logs).
  Recover from the callers' stores into mRequest and from PvUefiRuntimeDxe's variable paths.
- PvUefiLib.h public prototypes -> send to the OVMF-build session ASAP (unblocks B13 crypto delegation):
  esp. PvUefiPkcs7GetSigners / PvUefiX509GetTbsCert / PvUefiAuthenticodeVerify signatures.
- PvUefiPortIOCall (sub_89c6e6): streaming path (magic 0x1C2198CB, sizes 0x116C/0xC84/0x516C), PEI pre-share.
- InitRequest (sub_89ca84); PvUefiGoneVirtual; the shared-page allocation path (asserts 629/646/651).
- Function ABI: determine EFIAPI vs internal per the GSetup lesson (external EFIAPI symbols; one .c per
  function; see tools/reconstruct-module.md).

## RESUME STATE (read this first after a context reset)

Task: reconstruct GCE's PvUefiLib (single file PvUefiLib.c, ~1400+ lines) + the two wrapper modules,
to byte-identical, as ledger entries G21/G22/G23. Branch pvuefi-repro off goog-repro a0bc8d210b (or the
peer's newer tip after their B7 PCD-rename follow-up -- rebase then). Peer "Reproducing Google TDX OVMF
build" is the integrator (I commit -> send SHA+baseline line -> they merge/push) and owns CryptoPkg B13,
PlatformPei/DxeIpl, the PCDs, DSC library-set. I own GooglePkg/** (PvUefiLib + PvUefiPei + PvUefiRuntimeDxe
+ GooglePkg.dec + a GooglePkg/Include/Library/PvUefiLib.h [drafted] + one PvUefiLib block in OvmfPkgX64.dsc
[LibraryClasses]). Stay out of CryptoPkg/**, Makefile, Dockerfile, existing tools/.

Build/verify from research/goog-edk2/work/build:
  make build MODULE=GooglePkg/PvUefiRuntimeDxe/PvUefiRuntimeDxe.inf   (etc.)
  make asmdiff MOD=PvUefiRuntimeDxe   ;  make fnmatch MOD=X   ;  make compare
  tools/fndiff.sh <tgt.efi> <built.efi> <tS> <tE> <bS> <bE>   (per-function masked diff)
Apply the GSetup playbook (tools/reconstruct-module.md): NON-STATIC EFIAPI functions, ONE .c per
function, gBS->CopyMem, GUID copy by struct-assign, held EFI_INVALID_PARAMETER for constant-hoisting,
decl order = stack slots. Those got GSetup to 9/15 byte-identical.

Where to read each function (sub_ addrs are per-module; PvUefiLib.c is recompiled in each linker):
  Transport/core -> PvUefiPei.txt: PvUefiRead sub_89c32d, PvUefiWrite sub_89c2d9, PvUefiCall sub_89c881,
    PvUefiPortIOCall sub_89c6e6, InitRequest sub_89ca84, path predicate sub_89cf0c, sub_89ceec.
  Variables -> PvUefiRuntimeDxe.txt: GetVariable sub_404e73, SetVariable sub_4051e2,
    GetNextVariableName sub_40504f, QueryVariableInfo sub_40532c (request block global at data_40a0f8..).
  Crypto -> SecurityStubDxe.txt: Pkcs7GetSigners sub_407174, X509GetTbsCert sub_407462,
    AuthenticodeVerify sub_407002 (CALL code 6). GCE BaseCryptLib AuthenticodeVerify = sub_41152b.
  Still to find: PvUefiGetFirmwareInfo (asserts 1414/1418, DataSize==sizeof(FirmwareVersion)),
    PvUefiLogBootInfo, PvUefiLogModuleLoadEvent (DxeCore), PvUefiRegisterLockedVariable, PvUefiSetMode,
    PvUefiKernelPageTablesEnabled, PvUefiGoneVirtual, the shared-page alloc path.

PvUefiLib.c ASSERT line map (EXACT exprs; container has llvm-objdump at /opt/llvm-tools/bin now, so
tools/assertlines.py works). Regenerate/extend to other linkers:
  docker run --rm -u $(id -u):$(id -g) -v <goog-edk2-root>:/g goog-edk2:build bash -c \
    'llvm-objdump -d --no-show-raw-insn /g/modules/tdx/<MOD>.efi > /g/work/pvuefi/<MOD>.llvm.s'
  python3 -I tools/assertlines.py modules/tdx/<MOD>.efi work/pvuefi/<MOD>.llvm.s | grep PvUefiLib.c
Map so far (union of PvUefiPei+PvUefiRuntimeDxe+SecurityStubDxe):
  392  data == (1)                         [PortIOCall]
  423  data == 1
  425  data == portio_size
  488  !(Status < 0)                        [status check after a call]
  503  mRequestSharedPA != 0
  504  sizeof (PVUEFI_REQUEST_V1) <= _gPcd_FixedAtBuild_PcdOvmfPvUefiSharedMemSize
  524  mRequestSharedVA != ((void *) 0)
  629  !(Status < 0)                        [shared-page alloc]
  646  !PvUefiGoneVirtual ()
  651  Pages != ((void *) 0)
  1213 ((BOOLEAN)(0==1))                    [ASSERT (FALSE)]
  1259 InitialBufferSize == mRequestWrapper.mRequestStruct.Pkcs7GetSigners.BufferSize
  1260 InitialCertSize == mRequestWrapper.mRequestStruct.Pkcs7GetSigners.CertSize
  TODO 1414/1418 GetFirmwareInfo (DataSize==sizeof(FirmwareVersion)) -- in a module that links it (not the
  3 above); find the linker and re-run assertlines. File >= ~1420 lines. These 1259/1260 asserts also
  nail the request struct path name: mRequestWrapper.mRequestStruct.Pkcs7GetSigners.{BufferSize,CertSize}.

PVUEFI_REQUEST_V1: 0x145b0 bytes; Header {RequestSize, ...} + PVUEFI_CALL code + union
  mRequestWrapper.mRequestStruct.{GetVariable,...,Pkcs7GetSigners{BufferSize,CertSize},...}. Derive the
  union field-by-field from each caller's stores into the request block (GetVariable layout already in
  "Variable calls" above). Call codes: GetVariable=1 (sub_404c45(1)), AuthenticodeVerify=6.

NEXT ACTIONS (in order):
  1. Finish deriving PVUEFI_REQUEST_V1 (header + per-call union) from the callers.
  2. Finalize PvUefiLib.h (add firmware/log once decoded); commit-ready with G21.
  3. Reconstruct PvUefiLib.c (one .c per function under GooglePkg/Library/PvUefiLib/) matching the ASSERT
     line map; verify per function with fndiff against the three reference modules.
  4. PvUefiRuntimeDxe from source (G23) as first proof (smallest consumer); then PvUefiPei (G22); drop
     each from extract-blobs.py (tell peer to mirror). Rename tokens is the PEER's (B7 follow-up), not mine.
  5. Per piece: make compare IDENTICAL (or baseline-blobs tracks it), send peer SHA + baseline line.
