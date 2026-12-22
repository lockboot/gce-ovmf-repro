# GSetup reconstruction notes

Source: `work/gsetup/GSetup.efi` (UEFI_APPLICATION, FILE_GUID 40A7A3BE-1E67-4B86-92C4-72E3D32A207A,
VERSION 0.1) + `work/gsetup/GSetup.txt` (Binary Ninja HLIL). BN load base 0x400000 (.text file off
0x240). Target is the DEBUG_CLANGDWARF GCE build (hash eeea154c...); ASSERT file:line survive.

## What it does (confirmed from strings + control flow)
Google Secure Boot provisioning app. Finds `EFI\Google\GSetup` on an ESP, enrolls Secure Boot keys
and shim MOK lists from per-type subdirectories of `.bin` cert files, sets up a boot option, then
reboots. Exits (EFI_SECURITY_VIOLATION) if PK is already set. Build label string:
`GSetup Build: Fri Jan 10 09:00:00 2025`.

## Globals (.data, zero-init, set by lib constructors)
- `data_4064a0` = gImageHandle
- `data_4064a8` = gST  (gST+0x40 = ConOut)
- `data_4064b0` = gBS  (+0x118 OpenProtocol, +0x120 CloseProtocol, +0x138 LocateHandleBuffer)
- `data_4064d0` = gRT  (+0x48 GetVariable, +0x58 SetVariable, +0x68 ResetSystem)
- `data_406480`/`data_406490`/... = app state (current device, etc.)

## Entry chain (AutoGen + UefiApplicationEntryPoint, all library)
- `_start` @0x403665 = _ModuleEntryPoint: `sub_4044dd(ImageHandle,ST)` = ProcessLibraryConstructorList;
  `sub_4043ad()` = ProcessModuleEntryPointList -> UefiMain.

## UefiMain = sub_4043ad  [APP]
1. `sub_4037d8(&dirHandle, &out18, Print("G"))` — locate the ESP that has `EFI\Google\GSetup`.
2. `sub_403b39(dirHandle, out18)` — set up Boot####/BootOrder (refs u"Boot", u"BootOrder"); Print("C").
3. `sub_40436a()` — PK present? reads GetVariable("PK", gEfiGlobalVariable, 0,&sz,0); true iff
   result == EFI_BUFFER_TOO_SMALL (0x8000000000000005).
4. if PK NOT present: `sub_40430f(dirHandle)` — loop enroll all 6 cert types (see table).
   else: result = EFI_SECURITY_VIOLATION (0x800000000000001A), Print("G") "exiting as PK already set".
5. Print("D"); gRT->SetVariable(u"Boot0064", gEfiGlobalVariable, 7, 0, 0) — delete Boot0064.
6. if a failure flag set: Print("G"); gRT->ResetSystem(EfiResetWarm?,0,0,0) — reboot.

## Cert enrollment table @ data_4063d0  (6 entries x 0x20 bytes)
struct { EFI_GUID VendorGuid; CHAR16 *Name; UINT64 Attributes; }
Enrollment order (PK last so it locks SB):
| # | Name (subdir + var) | VendorGuid | Attributes |
|---|---|---|---|
| 0 | KEK  | gEfiGlobalVariable (8be4df61-93ca-11d2-aa0d-00e098032b8c) | 0x67 = NV\|BS\|RT\|TIME_BASED_AUTH\|APPEND_WRITE |
| 1 | db   | gEfiImageSecurityDatabase (d719b2cb-3d3a-4596-a3bc-dad00e67656f) | 0x67 |
| 2 | dbx  | gEfiImageSecurityDatabase | 0x67 |
| 3 | MokList  | shim MOK (605dab50-e046-4300-abb6-3dd810dd8b23) | 0x03 = NV\|BS |
| 4 | MokListX | shim MOK | 0x03 |
| 5 | PK   | gEfiGlobalVariable | 0x27 = NV\|BS\|RT\|TIME_BASED_AUTH (no APPEND; set) |
(The loop runs rdx=0..0xa0 step 0x20, breaks when rdx+0x20==0xe0, i.e. 6 entries.)

## enroll-one = sub_4040fc(dirHandle, entry)  [APP]
- Print("L") entry->Name ("Looking for %s certificates...").
- dirHandle->Open(&subdir, entry->Name, EFI_FILE_MODE_READ=1, 0).
  - EFI_NOT_FOUND (0x800000000000000E) -> Print("N") "No %s certificate directory found", return SUCCESS.
  - other error -> Print("E"), return it.
- else iterate directory entries (sub_402f75 = FileHandleRead/ReadDir library): for each file:
  - name suffix check via sub_400788(name+0x50, &"." / &".." ) to skip "." "..";
  - `.bin` files vs others: counts non-"."/".." entries (r12); if >=2 and name!=".bin" -> error;
  - Print("F") filename ("Found cert file %s (%d bytes)");
  - sub_403cb4(fileinfo) classify; then sub_403ec1 (bin/raw cert -> set var) or sub_403fba (append
    EFI_SIGNATURE_LIST / auth2 -> set var). Both call gRT->SetVariable with entry->Attributes.
- cleanup: free fileinfo, close subdir.

## Other APP functions (to reconstruct)
- sub_4037d8  locate ESP dir: LocateHandleBuffer(ByProtocol, SimpleFileSystem); for each handle
  sub_4036bc opens volume + `EFI\Google\GSetup`; error "multiple GSetup directories" if found twice.
- sub_4036bc  OpenProtocol(SimpleFileSystem)+OpenVolume+Open(u"EFI\Google\GSetup", READ) on one device.
- sub_403b39  boot-option setup: build Boot%04x device path + description, set Boot####, update
  BootOrder (GetVariable/SetVariable u"BootOrder"); strings "Adding Boot%04x", "Invalid boot specifier".
- sub_40430f  enroll loop over the table (calls sub_4040fc per entry).
- sub_40436a  PK-present check (above).
- sub_403ec1  set a raw/bin cert into the variable (gRT->SetVariable).
- sub_403fba  prepend/append signature list + auth2, then SetVariable ("prepend siglist/auth2").
- sub_403cb4  classify cert file (ret 0 => bin/raw path).
- sub_40475d  (300 lines) boot-entry builder (DevicePath+FileHandle+PrintLib+SafeString refs) — APP.
- sub_403542  Print wrapper -> sub_40343c (UefiLib InternalPrint) to gST->ConOut. Format args seen:
  "G","E","C","L","D","N","F" (need exact format strings — resolve from the .rodata the call sites point
  to; several full messages exist: "Looking for %s certificates...", "No %s certificate directory
  found.", "Found cert file %s (%d bytes)", etc.).

## LIBRARY functions (come from edk2, should byte-match automatically)
- sub_40343c InternalPrint, sub_403640 CatSPrint / sub_403576 CatVSPrint (UefiLibPrint.c)
- sub_40306a, sub_402f75 (UefiFileHandleLib.c), sub_40522c (250 lines, no app strings — likely
  PrintLibInternal BasePrintLibSPrintMarker or a DevicePath-to-text formatter)
- SafeString.c, PrintLib*, UefiDevicePathLib, BaseMemoryLib wrappers, IoLib, DebugLib, MemoryAllocation
  (sub_402a0e AllocatePool, sub_402a5f FreePool), DivU64x32Remainder, etc. — the low 0x400240-0x402xxx
  range is mostly these.

## Library set for the INF (from __FILE__ + the above)
BaseLib, BaseMemoryLib, UefiApplicationEntryPoint, DebugLib(PlatformDebugLibIoPort), BaseIoLibIntrinsic,
MemoryAllocationLib(UefiMemoryAllocationLib), PrintLib(BasePrintLib), UefiBootServicesTableLib,
UefiRuntimeServicesTableLib, DevicePathLib(UefiDevicePathLib), FileHandleLib, UefiLib.
PCDs: PcdMaximumUnicodeStringLength / PcdMaximumAsciiStringLength (SafeString asserts present).

## Print = sub_403542 (CORRECTED)
sub_403542 is UefiLib `Print(Format, ...)` (EFIAPI/MS-ABI: Format in rcx; body = InternalPrint(Format,
gST->ConOut, VA_LIST)). It IS a library function. BN's "G"/"E"/"L"/"W"/"P"/"N"/"F" single-char args are
mis-renders; the real format pointer is whatever the call-site lea/mov loads. Resolve from disasm, not
HLIL. UefiMain's static formats (by RVA): 0x5df8 "GSetup Build: Fri Jan 10 09:00:00 2025", 0x5ee6 "Error:
GSetup failed to find GSetup directory.", 0x5fdc "Error: GSetup failed to setup Bootxxxx and BootOrder.",
0x615a "Checking for presence of PK...", 0x5f46 "GSetup exiting as PK is already set.", 0x5e48 "Deleting
GSetup boot entry: Boot0064", 0x6122 "GSetup Rebooting System...". Enroll/cert msgs: 0x60e2 "Looking for
%s certificates...", 0x604a "No %s certificate directory found.", 0x619a "Found cert file %s (%d bytes)",
0x5cb2 "Prepend siglist ...", 0x5d24 "Prepend auth2 ...", 0x5c64 "Located GSetup directory on %s device",
0x6092 "Error: Multiple PK certificates found.", 0x5d92 "No entries found in boot file - missing new line?"

## GUIDs (edk2-provided unless noted)
- data_406208 = gEfiGlobalVariableGuid; data_406278 = gEfiSimpleFileSystemProtocolGuid;
  data_406238 = gEfiDevicePathProtocolGuid (HandleProtocol in sub_402ce8);
  data_406228 = gEfiCertPkcs7Guid (sub_403cfa validates buf+0x16==0xef1 && owner==this).
- EFI_CERT_X509_GUID a5c059a1-94e4-4aa7-87b5-ab155c2bf072 (written in sub_403dfb siglist header).
- EFI_CERT_TYPE_PKCS7_GUID 4aafd29d-68df-49ee-8aa9-347d375665a7 (sub_403d29 auth2).
- MOK vendor GUID 605dab50-e046-4300-abb6-3dd810dd8b23 (MokList/MokListX entries). [define ourselves]
- SignatureOwner GUID d281fad2-8d88-47a4-9792-5baa47bb1b89 (data_4063c0/c8). [define ourselves]

## Cert-set paths (per file in a cert subdir)
- sub_403cb4(fileinfo): return 0 if name ends ".bin" else 2.
- .bin  -> sub_403ec1: Open+FileHandleRead whole file; sub_403cfa validate; gRT->SetVariable(entry.Name,
  entry.Guid, entry.Attrs, size, buf). Raw authenticated payload set directly.
- other -> sub_403fba: read file; sub_403dfb WrapInSignatureList (EFI_SIGNATURE_LIST: type=X509,
  SignatureSize=size+0x10, one EFI_SIGNATURE_DATA {owner GUID, cert}); if Attrs&0x20 (TIME_AUTH) also
  sub_403d29 WrapInAuthV2 (EFI_TIME via gRT->GetTime + WIN_CERTIFICATE_UEFI_GUID/PKCS7, dwLength 0x1c);
  gRT->SetVariable(...). gBS+0x160 = CopyMem.

## Boot setup = sub_403b39(dirHandle, deviceHandle)  [APP]
- GetVariable("BootOrder") -> if exists Print("Warning: Overwriting existing BootOption variable").
- dirHandle->Open(&bootfile, u"Boot", READ). alloc 0x400 line buffer.
- loop (max 100): sub_4033e9 EOF? ; sub_403158 FileHandleReadLine (library); skip empty / '#' (0x23)
  comment lines; else sub_4038dd(deviceHandle, index, line) build+set Boot#### (uses sub_40475d 300-line
  device-path/description builder, APP); index++.
- if 0 entries: Print("No entries found in boot file - missing new line?").
- sub_403a96(count, ...) write BootOrder. Strings: "Adding Boot%04x", "Invalid boot specifier: %s",
  "Failed to print boot specifier: %s".
  (sub_4038dd / sub_40475d / sub_403a96 / sub_4033e9 still need byte-level decode.)

## Remaining library (free from edk2)
sub_40343c InternalPrint, sub_403640/403576 CatSPrint/VSPrint, sub_40306a/402f75/402f25/402f38/403158
FileHandleLib, sub_40522c (PrintLibInternal or DevPathToText), sub_402a0e/402a4a AllocatePool/Zero,
sub_402a5f FreePool, sub_402dbd/402dec DevicePathLib protocol, sub_400788/400c78 SafeString/compare,
sub_4006b4 StrLen, sub_400339 StrnCpyS, sub_402068 UnicodeVSPrint.

## BUILD STATUS (2026-12-22)
Source module written + builds clean in worktree. `make fnmatch`: 107/115 functions BYTE-EXACT
(all library code), built 7142 insns vs target 7462 (~320 short). fnmatch anchors on global symbols,
so it lumps ALL my static app functions into one "UefiMain" blob (~726 insns, ~0.200 similarity):
it cannot score my app functions individually, and the linear `asmdiff` is misaligned because my
source function order != target layout order. So the app functions still have real byte differences.

## App function -> target sub_ map (for per-function convergence)
Target intra-module order (ascending RVA) — reorder GSetup.c to this so asmdiff aligns:
  sub_4036bc OpenGSetupDirOnDevice, sub_4037d8 LocateGSetupDir, sub_4038dd AddBootOption,
  sub_403a96 WriteBootOrder, sub_403b39 SetupBootOptions, sub_403cb4 IsBinFile,
  sub_403cfa IsAlreadyAuth2, sub_403d29 WrapInAuthV2, sub_403dfb WrapInSignatureList,
  sub_403ec1 SetRawCert, sub_403fba SetWrappedCert, sub_4040fc EnrollTarget(enroll-one),
  sub_40430f EnrollAll, sub_40436a IsPkPresent, sub_4043ad UefiMain.
(sub_403542 Print is UefiLib, not ours.) EFI_LOAD_OPTION: +0 Attributes(u32,=ACTIVE), +4
FilePathListLength(u16), +6 Description[StrSize(line)], then FilePathList; alloc StrSize+DpSize+8.

## INLINING + FUNCTION-ORDER OBSTACLE (the real blocker to byte-identity)
Functions reordered in GSetup.c to target definition order. With natural edk2 flags clang INLINES my
single-caller static helpers (OpenGSetupDirOnDevice -> LocateGSetupDir etc.), collapsing the 15 app
functions. The TARGET keeps all 15 out of line. INF [BuildOptions] `*_*_*_CC_FLAGS = -fno-inline`
restores them (built 7142->7288, fnmatch 107->109). BUT clang then emits them in CALL-GRAPH order
(UefiMain FIRST/lowest RVA) while the target is DEFINITION order (UefiMain LAST). `-fno-function-
sections` does NOT fix it, so the reorder is at IR/emission level. Why the target is out-of-line +
definition-ordered under the same compiler -- two hypotheses:
  (a) Google built GSetup from MULTIPLE .c files (few funcs each) -> no cross-fn inlining; .text in
      [Sources]/link order. (No __FILE__ evidence: the app .c links no ASSERT.)
  (b) Target bodies are larger than my reconstructions, so -Oz declines to inline; once my bodies are
      byte-exact the natural build may stop inlining and match order on its own.
The -fno-inline[/-fno-function-sections] flags are VISIBILITY CRUTCHES for body convergence; the end
state must drop them (if (b)) or split GSetup into the right .c set (if (a)). Current best:
109/131 exact, built 7342 vs 7462 insns.

## BYTE-CONVERGENCE PROGRESS (per-function, tool: work/gsetup/fndiff.sh)
Method: build with INF [BuildOptions] `*_*_*_CC_FLAGS = -fno-inline` (keeps the 15 helpers out of line,
like the target). fndiff.sh masks layout-dependent operands (rip displacements, call/branch targets)
and diffs each function target-vs-built by address range (target RVAs in the map above; built from
GSetup.map symbols). 7/15 now byte-identical (masked); matching insns 5585 -> 5760 (target 7462).

Techniques that converged functions (apply these idioms to match Google's codegen):
- **EFIAPI on every static helper.** The target's internal functions use ms_abi (args rcx/rdx/r8,
  rsi/rdi callee-saved), not SysV. Adding EFIAPI to all 14 statics was the single biggest win (+173
  matching insns). Default edk2 CLANGDWARF is `-target x86_64-pc-linux-gnu` (SysV) with EFIAPI=ms_abi.
- **gBS->CopyMem, not CopyMem.** Google calls the boot service (gBS+0x160) for memory copies in the
  wrap funcs and AddBootOption's load-option build.
- **GUID copy = struct assignment, not CopyGuid().** No LTO, so CopyGuid can't inline; the target does
  `dst = srcGuid` (inline movq pair). External GUIDs (gEfiCertX509Guid) load from memory; a custom GUID
  must be a non-const extern global (mSigOwnerGuid: dropped STATIC CONST) or clang const-folds it to
  immediates.
- **IsAlreadyAuth2**: check wCertificateType==WIN_CERT_TYPE_EFI_GUID (0xEF1, offset 0x16), combine the
  two conditions in one `if`, and `return CompareGuid(...) != 0` (the `!= 0` blocks the tail-call).
- **WrapInAuthV2**: dwLength = sizeof(WIN_CERTIFICATE_UEFI_GUID) (0x1c, incl CertData[1]+pad), not
  OFFSET_OF(,CertData); Print the delta as the constant sizeof(EFI_VARIABLE_AUTHENTICATION_2) (0x2c),
  not NewSize-*Size; and Print BEFORE AllocatePool (sub_403d29 order; but sub_403dfb/WrapInSignatureList
  allocs first -- order differs per function, follow the HLIL).
- **ClassifyCert** (was IsBinFile): takes EFI_FILE_INFO*, returns UINTN 0 (.bin) / 2 (other), not BOOLEAN.
- **OpenGSetupDirOnDevice**: ConvertDevicePathToText(dp, TRUE, TRUE), not FALSE,FALSE.

Remaining 8 (harder -- compiler micro-decisions): LocateGSetupDir (-2), WriteBootOrder (-8),
SetupBootOptions (-4), EnrollTarget (-13, init ordering + a constant-reuse trick: NOT_FOUND derived as
INVALID_PARAMETER+0xc), UefiMain (+6), and 3 same-size regalloc/stack-slot diffs (AddBootOption,
SetRawCert [two stack slots swapped], SetWrappedCert). These need exact source idioms / variable order
to make clang's register allocator and constant materialization match; iterative, uncertain.

## Next (final mile)
1. Per-function body convergence: with -fno-inline giving 15 visible functions, diff each app function
   (target sub_ vs built symbol) and fix register/control-flow byte diffs to IDENTICAL. Use
   `objdump -d --start-address/--stop-address` per function (target addrs in the map above; built
   addrs from GSetup.map symbols).
2. Resolve inlining/order: after bodies match, test dropping -fno-inline (hypothesis b); if still
   inlined, try splitting GSetup.c into per-function .c files in [Sources] (hypothesis a) so the .o/
   link order gives the target definition-order layout.
3. `make compare` IDENTICAL -> rebase gsetup-repro onto peer tip, hand branch + G20 ledger text,
   drop GSetup from tools/extract-blobs.py BLOBS.
