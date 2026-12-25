# FallbackEmulationLib: behaviour decoded from the BdsDxe HLIL

Source: `hlil/BdsDxe.txt` (Binary Ninja export, image base 0x400000). Target image
`images/gce-ovmf-tdx-624ac419.fd`. All addresses below are image VA (0x400000 + target .text off).
This replaces the provisional guesses in `bdsdxe-hlil-needs.md` section 1.

## Helper identity map (sub_ -> name)
- sub_41756b EmulateFallbackShim          sub_4168b7 GetBootInfo
- sub_416659 FindBootCsvDirectory         sub_41629d FindBootCsvWithinDirectory
- sub_416d64 CompareCsvTargetToBootLoader sub_417069 ParseCsvAndAddBootOption
- sub_41747f ProcessCsv                   sub_415f35 ReadFileToNewBuffer
- sub_41618e OpenFile                     sub_415bde ReadDirectory
- sub_415d0c GetFileInfo (type+size)      sub_415b58 StrCaseCmp
- sub_415bce FallbackEmulationEnabled
Platform/BaseLib: sub_403915 StrStr, sub_4036c9 StrLen, sub_40124e CompareMem,
sub_40191b FreePool, sub_401992 ReallocatePool, sub_416bd4 FileDevicePath-node builder,
sub_4062c0 FileDevicePath(DeviceHandle, FilePath), sub_410308 EfiBootManagerInitializeLoadOption,
sub_40feb9 EfiBootManagerAddLoadOptionVariable, sub_41097b EfiBootManagerFreeLoadOption.
DEBUG expands to sub_405ccf()&&sub_405ce6(level) ? sub_405a93(level, fmt, ...).

## String/constant pool (exact literals, UTF-16)
- u"\EFI" (data_428c16, bytes 45 00 46 00 49 00 00 => "EFI"; opened relative to Root)
- u".." (data_428ce8) and u"." (data_428cea) -- overlapping pool (".."+NUL, "." starts at 2nd dot)
- u"," field separator (data_428cee)       - u"\n" line separator (data_429386)
- u"boot" (dir to skip), u"BOOT.CSV", u"BOOTX64.CSV" (csv names, UPPERCASE literals)
- u"\EFI\BOOT\BOOTX64.EFI" (bootloader), u"\EFI\BOOT\FBX64.EFI" (fallback)
- \r handling: before a found \n, if prev char == 0x0d it is zeroed (strip CRLF).

## BootInfo struct (arg3, 5 x UINT64 / EFI_FILE_PROTOCOL*)
  [0] CsvDir   (the \EFI\<vendor> dir that held the csv; set *arg3=dir in FindBootCsvWithinDirectory)
  [1] BootCsv  (handle of BOOT.CSV)        [2] ArchCsv (handle of BOOTX64.CSV)
  [3] BootLoader (\EFI\BOOT\BOOTX64.EFI)   [4] EfiDir  (the \EFI directory handle)

## StrCaseCmp (sub_415b58)  -- CORRECTION to the brief
The image HAS StrCaseCmp; it is NOT absent. Our source version is functionally identical
(null-guard returns 1; uppercase both chars; return (INTN)A-(INTN)B). DO NOT drop ours.
Only byte-gap: the image tests "is lowercase" as a single UNSIGNED compare
`(UINT16)(c - L'a') < 26` (asm: `c-0x61 u>= 0x1a` keep, else c-0x20), whereas ours uses two
signed compares `(c>='a') && (c<='z')`. Rewrite the two uppercase conditionals to the single
unsigned-subtract form to close the 8/41 funcmatch gap.

## EmulateFallbackShim (sub_41756b) -- orchestrator (ours already matches, incl. "Attemping" typo)
if !FallbackEmulationEnabled -> DEBUG_INFO "Emulating fallback is disabled for this boot.\n"; return.
DEBUG_INFO "Attemping to emulate the fallback shim.\n"
LocateHandleBuffer(ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles)   [gBS+0x138]
 (data_429850 = gEfiSimpleFileSystemProtocolGuid)
on error / count 0 -> DEBUG_INFO "Found no filesystems - skipping fallback emulation.\n"
DEBUG_INFO "Found %d file systems\n", Count
for each handle:
  DEBUG_INFO "Processing file system %d\n", Index
  OpenProtocol(h, &SimpleFsGuid, &Fs, gImageHandle, NULL, GET_PROTOCOL)                       [gBS+0x118]
  if error/NULL -> DEBUG_INFO "Unable to open file system protocol.\n"; continue
  GetBootInfo(Fs, &Found, &BootInfo)            (BootInfo accumulates; [4] CsvDir carried across FS)
  CloseProtocol(h, &SimpleFsGuid, gImageHandle, NULL)                                          [gBS+0x120]
  on error -> DEBUG_WARN "Unable to get boot info for file system %r\n"
  if Found && FoundIndex already set -> DEBUG_WARN "Found two filesystems with boot dirs %d and %d\n"; break
  track FoundIndex (only if a boot dir / loader was actually found)
after loop, if FoundIndex < 0 -> (no csv) skip
else DEBUG_INFO "Found exactly 1 set of CSVs (in the same dir) at index %d\n", FoundIndex
  ProcessCsv(ArchCsv, CsvDir, BootLoader, Handles[FoundIndex])
  if error -> DEBUG_INFO "Arch CSV failed so trying boot.csv\n"; ProcessCsv(BootCsv, ...)
  DEBUG "ProcessCsv returned with status: %r\n"
cleanup: FreePool(Handles); close the per-call protocols.

## GetBootInfo (sub_4168b7)
*Found = FALSE; zero a 0x30-byte read-buffer state on stack.
Fs->OpenVolume(&Root)   on fail -> DEBUG_WARN "%a: File system open failed: %r\n","GetBootInfo"
OpenFile(Root, u"\EFI", &IsDir, &EfiDir)  (via OpenFile helper; IsDir must be TRUE)
  fail/not-dir -> DEBUG_INFO "%a: Open EFI directory failed: %r\n"; return OK (not found)
*Found = TRUE
if BootInfo[4] (EfiDir/CsvDir) already set from a previous FS -> DEBUG_WARN
    "%a: Found two volumes with EFI Dirs.\n"; return OK
BootInfo[4] = EfiDir
FindBootCsvDirectory(EfiDir, &BootInfo)        (fills [0] CsvDir, [1] BootCsv, [2] ArchCsv)
OpenFile(Root, u"\EFI\BOOT\BOOTX64.EFI", &IsDir, &BootLoader)
  if IsDir or fail -> DEBUG_WARN "%a: Unable to find bootloader: %r, IsDir:%d\n"
  else OpenFile(Root, u"\EFI\BOOT\FBX64.EFI", &IsDir, &Fb)
    if IsDir or fail -> DEBUG_WARN "%a: Unable to find fallback: %r, IsDir:%d\n"
    if BootInfo[0] (CsvDir found) && BootInfo[3]==0 -> BootInfo[3] = BootLoader
cleanup: close Root, close EfiDir (unless == BootInfo[4]), close BootLoader (unless == BootInfo[3]),
         FreePool(read buffer). Status on close folded only if result>=0 (rax s>>63 & rax).

## FindBootCsvDirectory (sub_416659) -- iterate \EFI/<vendor> subdirs
EfiDir->SetPosition(0)  fail -> DEBUG_WARN "%a: Set position EFI directory failed: %r\n"
loop ReadDirectory(EfiDir):
  entry==NULL (end) -> DEBUG_INFO "%a: Done Scanning for directories\n"; return 0
  read fail -> DEBUG_WARN "%a: Unable to read directory %r\n"
  name = Info->FileName (Info + 0x50)
  if name != "." && name != ".." && name != "boot":            (all three StrCaseCmp != 0)
     DEBUG_INFO "%a: Scanning %s for csv.\n"
     OpenFile(EfiDir, name, &IsDir, &SubDir)
     if IsDir -> FindBootCsvWithinDirectory(SubDir, &BootInfo)
     else      -> DEBUG_INFO "%a: Skipping previous file as it is not a dir\n"
     close SubDir unless == BootInfo[0]
     open fail (not continue) -> DEBUG_WARN "%a: Open EFI file failed: %r\n"

## FindBootCsvWithinDirectory (sub_41629d) -- find BOOT.CSV / BOOTX64.CSV in one dir
SubDir->SetPosition(0) fail -> DEBUG_WARN "%a: Unable to set directory position: %r\n"
loop ReadDirectory(SubDir), max 24 entries (counter starts 0x18, decrements; 0 -> DEBUG_WARN
    "%a: Directory had too many files %d\n"):
  entry==NULL -> return 0;  read fail -> DEBUG_WARN "%a Unable to read directory %r\n" (no colon!)
  Info NULL -> DEBUG_WARN "%a: Info was unexpectedly NULL!\n"; return error
  name = Info+0x50
  slot = &BootInfo[1]; if StrCaseCmp(name,"BOOT.CSV")!=0 { slot=&BootInfo[2];
         if StrCaseCmp(name,"BOOTX64.CSV")!=0 continue; }
  DEBUG_INFO "%a: Looking at %s to see if it is a csv.\n"   (printed before the name tests above)
  DEBUG_INFO "%s is a csv!\n", name
  if BootInfo[0] set to a different dir -> DEBUG_WARN "%a: Found multiple dirs with a csv.\n"; return err
  else if *slot already set -> DEBUG_WARN "%a: Found duplicate csv: %s\n"
  else OpenFile(SubDir, name, &IsDir, &CsvHandle)
       fail -> DEBUG_WARN "%a: Open EFI file %s failed: %r\n"; return err
       if IsDir -> DEBUG_WARN "%a: CSV %s was a directory\n"; close it
       else *slot = CsvHandle; BootInfo[0] = SubDir   (claim this dir)

## ProcessCsv (sub_41747f)
if any of (CsvFile, CsvDir, BootLoader, DeviceHandle) NULL -> DEBUG_WARN "%a: One Handle was NULL\n"
ReadFileToNewBuffer(MAX_UINT32, &Size, &Buf, CsvFile)
 fail/empty -> return err
else ParseCsvAndAddBootOption(DeviceHandle, CsvDir, BootLoader, Buf); FreePool(Buf)

## ParseCsvAndAddBootOption (sub_417069)
skip UTF-16 BOM (0xFEFF) if present.
StrStr(line, u"\n"): if a newline exists and text follows it (second StrStr non-NULL)
   -> DEBUG_WARN "CSV Had multiple lines.\n"; goto dump-on-error
   else strip trailing \r (if char before \n == 0x0d) and NUL-terminate at the \n.
Parse 3 comma fields of the single line:
   field1 filename: StrStr(line, ",") NULL -> DEBUG_WARN "CSV had no filename.\n"
   field2 label:    StrStr(after, ",") NULL -> DEBUG_WARN "CSV had no label.\n"
   field3 options:  StrStr(after, ",") optional (NUL-terminate if present)
FilePath = FileDevicePath-node(CsvDir, filename); if NULL -> (skip, no debug)
DevPath  = FileDevicePath(DeviceHandle, FilePath); NULL -> DEBUG_WARN "Unable to make device path.\n"
DEBUG_INFO "Comparing csv target to boot.efi\n"
CompareCsvTargetToBootLoader(<dbg?>, filename, BootLoader, CsvDir)  (<0 -> result, abort)
OptLen = StrLen(options); OptPtr = options if non-empty else NULL
EfiBootManagerInitializeLoadOption(&Opt, LoadOptionNumberUnassigned(0x10000),
     LoadOptionTypeBoot(2), ACTIVE(1), label, DevPath, OptPtr, OptLen*2)
   <0 -> DEBUG_WARN "Unable to init load option %r.\n"
EfiBootManagerAddLoadOptionVariable(&Opt, 0); EfiBootManagerFreeLoadOption(&Opt)
   <0 -> DEBUG_WARN "Unable to add load option %r.\n"
   else -> DEBUG_INFO "Fallback Success: Added boot option to %x.\n", Opt.OptionNumber; result=0
cleanup FreePool(DevPath/FilePath).
dump-on-error: DEBUG_INFO "Dumping CSV On Error:"; for each CHAR16 print "%c(0x%x), ",
   emit "\n" every 10 chars; trailing "\n".

## CompareCsvTargetToBootLoader (sub_416d64)
zero a 0x48 info buffer. OpenFile(CsvDir, shimname, &IsDir, &Shim)
  IsDir/fail -> DEBUG_WARN "Unable to open shim %r, IsDir:%d\n"
GetFileInfo(BootLoader) -> loader info; fail -> DEBUG_WARN "Unable to get loader info %r\n"
if loader.FileSize != shim.FileSize -> DEBUG_WARN "Loader size %d differed from shim size %d\n"
else:
  ReadFileToNewBuffer(0xFA0=4000, &ShimSz, &ShimBuf, Shim)   fail -> "Unable to read shim %r\n"
  ReadFileToNewBuffer(0xFA0, &LoadSz, &LoadBuf, BootLoader)  fail -> "Unable to read loader %r\n"
  if ShimSz != LoadSz -> DEBUG_WARN "Shim and Loader size differs\n"
  else if CompareMem(LoadBuf, ShimBuf, ShimSz) == 0 ->
       DEBUG_INFO "Shim and default loader were the same!\n"; return 0 (MATCH)
  else -> DEBUG_WARN "Shim and Loader data differs\n"
cleanup: close Shim; FreePool(loaderinfo, ShimBuf, LoadBuf, info).

## ReadDirectory (sub_415bde) / ReadFileToNewBuffer (sub_415f35) / OpenFile (sub_41618e)
ReadDirectory: File->Read(&Size=0) to size a probe; cap 0x4001 (16385) per entry, max buffer 0x4000;
  reuse caller buffer if big enough else ReallocatePool; strings "%a: Unable to resize buffer to %d
  from %d\n","ReadDirectory" and "%a: Unable to resize buffer to %d above max size: %d\n".
OpenFile: Dir->Open(&New, name, MODE_READ(1), 0); then GetFileInfo to set IsDir;
  "%a: Open file failed %s: %r\n","OpenFile" and "%a: Determining file type failed %s: %r\n".
