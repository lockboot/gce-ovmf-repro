# PvUefiLib: outline from the binary

What GCE's `PvUefiLib` (GooglePkg, no source) is, as far as the TDX image (`images/gce-ovmf-tdx-624ac419.fd`)
shows. Basis for reconstructing it. Sources: strings, ASSERT file/line pairs (`tools/assertlines.py`),
and the Binary Ninja HLIL exports in `modules/tdx/*.txt` (mainly `PvUefiPei.txt`). Everything here is
read from the binary; names in the ASSERT/DEBUG strings are Google's, other names are ours.

## What it is

The guest side of GCE's paravirtual UEFI interface: a call into the hypervisor (VMM), used for the
services Google keeps on the host instead of in the guest. Those are UEFI variables (there is no NV
variable store in the image), the Secure Boot signature checks (PKCS#7/X.509/Authenticode), and
logging/telemetry and firmware info. It is a library linked into the modules that make host calls.
Its log prefix is `PvUefi: %a Ln%d` (function name, line).

## Who links it

`PvUefiLib.c` (by its ASSERT strings) is in 11 modules: `PvUefiPei`, `PvUefiRuntimeDxe` (GooglePkg),
`DxeCore`, `BdsDxe`, `UiApp`, `AmdSevDxe`, `PlatformPei`, `PlatformDxe`, `SecurityStubDxe`, `Tcg2Pei`, `Tcg2Dxe`.
`CpuDxe` and `CpuMpPei` contain only `PvUefiRead`/`PvUefiWrite` (the register accessors, see below)
without the rest of the library, so that part is likely a separate header or small library.

## Functions (names from `__func__` in its DEBUG strings)

| Function | Role (from strings/callers) |
|---|---|
| `PvUefiRead(Reg)` / `PvUefiWrite(Reg, Data)` | 32-bit port I/O on the PvUefi register block |
| `PvUefiCall` | main call path: request block in memory, address written to the device |
| `PvUefiPortIOCall` | alternative call path that streams the request through the port |
| `PvUefiGetVariable`, `PvUefiSetVariable`, `PvUefiGetNextVariableName`, `PvUefiQueryVariableInfo`, `PvUefiRegisterLockedVariable`, `PvUefiSetMode` | UEFI variable service (consumed by `PvUefiRuntimeDxe`); logs `GetVariable(%s, %g, %d)` etc. |
| `PvUefiAuthenticodeVerify`, `PvUefiPkcs7GetSigners`, `PvUefiX509GetTbsCert` | Secure Boot crypto on the host; called from GCE's `BaseCryptLib` (`AuthenticodeVerify`, `Pkcs7GetSigners`, `X509GetTBSCert`, see notes/PATCHES.md B13) |
| `PvUefiGetFirmwareInfo` | firmware version query (ASSERT `DataSize == sizeof (FirmwareVersion)`) |
| `PvUefiLogBootInfo`, `PvUefiLogModuleLoadEvent` | telemetry to the host (module loads from DxeCore; one-way, result only logged) |
| `PvUefiKernelPageTablesEnabled` | a host-provided flag (consumer to be identified) |
| `PvUefiGoneVirtual` | runtime state: after `SetVirtualAddressMap` (ASSERT `!PvUefiGoneVirtual ()` on the allocation path) |

## Transport

- **Register block: I/O ports 0xAD80 + 4*Reg.** `PvUefiRead(Reg)` = `IoRead32 (0xAD80 + Reg * 4)`,
  `PvUefiWrite(Reg, Data)` = `IoWrite32 (0xAD80 + Reg * 4, Data)` (PvUefiPei `sub_89c32d`/`sub_89c2d9`).
  Under TDX/SEV-ES these go through the TDVMCALL / #VC paths of `IoLib` (so the host sees every access).
- **Request block:** `PVUEFI_REQUEST_V1` with a header (`mRequest.Header.RequestSize`) and per-call payloads
  (a union: `mRequestWrapper.mRequestStruct.Pkcs7GetSigners.BufferSize` etc.). Size 0x145B0 bytes (~83 KB)
  as copied by `PvUefiCall`. Bounded by FixedAtBuild `PcdOvmfPvUefiSharedMemSize`
  (ASSERT `sizeof (PVUEFI_REQUEST_V1) <= PcdOvmfPvUefiSharedMemSize`). The call code is logged as
  `PVUEFI_CALL=%d`; AuthenticodeVerify is code 6 (notes/security/slop/NOTES-GOOG-EDK2.md).
- **`PvUefiCall`** (PvUefiPei `sub_89c881`):
  1. Choose where the request lives. Either a fixed physical address (default 0x1600000, kept in a
     global, presumably for non-confidential guests) or memory shared with the host
     (`mRequestSharedPA`/`mRequestSharedVA`, allocated with `AllocateSharedPages` and made shared through
     `MemEncryptSev/Tdx` `SetMemorySharedOrPrivate`, ASSERTs `mRequestSharedPA != 0`,
     `mRequestSharedVA != NULL`, `Pages != NULL`). Which branch depends on a predicate still to be named
     (`sub_89cf0c`).
  2. Copy the request there (`CopyMem`, 0x145B0 bytes in the fixed-address path).
  3. `PvUefiWrite (0, RequestPA)`; log `RequestPA=0x%Lx`.
  4. Poll `PvUefiRead (0) & 3` while it reads 2 (busy).
  5. Copy the response back (and check status).
- **`PvUefiPortIOCall`** (PvUefiPei `sub_89c6e6`): streams instead of sharing memory.
  1. Check a register reads 1 (ASSERT at `PvUefiLib.c:392` `data == (1)`).
  2. Write magic `0x1C2198CB`, then `1`, then a size: 0x116C, or 0xC84, or 0x516C, chosen by bits 16/17 of
     a global feature word (`data_89e198`, presumably negotiated with the host).
  3. Write the request words one by one, or with a string-I/O helper (`sub_89c3d0`) when a predicate
     holds (`sub_89c253`).
  4. Spin until ready (`sub_89c3ab`), check `data == 1` (line 423) and `data == portio_size` (line 425),
     then read the response back.
  Probably the path for confidential guests where a shared page is not set up yet (PEI); to confirm.

## Source shape (`PvUefiLib.c` ASSERT lines)

392/423/425 port-I/O call; 488 status check; 503/504/524 shared-request setup (`mRequestSharedPA`,
size check against the PCD, `mRequestSharedVA`); 629/646/651 shared-page allocation (`!PvUefiGoneVirtual ()`,
`Pages != NULL`); 1213 `ASSERT (FALSE)`; 1259/1260 `Pkcs7GetSigners` response-size checks; 1414/1418
`PvUefiGetFirmwareInfo` (`Status == EFI_NOT_FOUND`, `DataSize == sizeof (FirmwareVersion)`). The file is
at least ~1420 lines. These line numbers are reconstruction targets: they are embedded in the image.

## Security relevance

- Everything this library carries is data crossing to the hypervisor and back: variable contents,
  Secure Boot verdicts, firmware info, logs. None of it is measured. In a TD the host is untrusted, so the
  guest must treat every response as attacker-controlled. Checks to make in the reconstruction: bounds
  on every response length copied back into guest buffers (e.g. the `Pkcs7GetSigners` size asserts are
  ASSERTs only, compiled into this DEBUG build but not a production guard), and that no response is
  ever used as code or a code pointer (notes/security/slop/NOTES-GOOG-EDK2.md "PvUefi call sites" found data only).
- The Secure Boot decision is the host's (`PvUefiAuthenticodeVerify`), as already established.
- The fixed-address path (0x1600000) writes the request into guest memory at a host-known address
  outside the shared-page scheme; worth confirming it is never taken in a TD.

## Reconstruction plan

1. Recover `PVUEFI_REQUEST_V1` (header, call codes, per-call payloads) from the callers' stores into
   the request block and the `PvUefiRuntimeDxe` variable paths.
2. Write `GooglePkg/Library/PvUefiLib` (+ a `GooglePkg.dec` with `PcdOvmfPvUefiSharedMemSize` and the
   protocol/GUIDs), matching the ASSERT line numbers above, and verify per function with
   `tools/funcmatch.py` in the smallest consumer first (Tcg2Pei or PlatformPei).
3. Then the GCE `BaseCryptLib` Pk files (notes/PATCHES.md B13), `PvUefiPei`, `PvUefiRuntimeDxe`, and the
   PvUefi call sites in the patched standard modules.
