# FallbackEmulationLib CODE-DIFF: helper argument-order alignment (continuation)

Root cause of the "heavy churn" (292/288): our semantic reconstruction chose different
ARGUMENT ORDERS for the lib-internal helpers than Google. Behaviour is identical and already
documented (notes/slop/fallback-emulation-hlil.md); this is pure byte-exactness work. All helpers are
external, non-EFIAPI (matches the image) - only the arg order differs. Fixing each helper's
prototype + all call sites moves functions CODE-DIFF -> REGALLOC and makes callers anchor at the
right target address.

Method per helper: read the image sub_ body (tools/hlil.py body <sub> on work/lane3/hlil/BdsDxe.txt)
and its call sites; map each arg by USAGE (which protocol method / which OUT store), not by BN's
rsi/rdi labels (BN mislabels the MS x64 ABI). Then reorder our prototype + every caller, build,
`verify-lead.py BdsDxe <fn>`, expect REGALLOC and correct best-window address. One commit per helper.

## DONE
- ReadFileToNewBuffer (sub_415f35): image (MaxSize, OUT Size, OUT Buffer, File); was (File, OUT
  Buffer, OUT Size, MaxSize). Fixed + guard/init order. Commit 5d9ae05b02. -> REGALLOC.

## TODO (image arg order to confirm from the HLIL, then reorder our prototype + callers)
- ParseCsvAndAddBootOption (sub_417069): image appears to be (DeviceHandle, BootLoader, CsvDir, Csv)
  - from ProcessCsv's call sub_417069(arg1,arg2,arg3,buf) + body: sub_416bd4(arg3=CsvDir, filename),
  sub_4062c0(arg1=DeviceHandle, devpath), sub_416d64(_, filename, arg2=BootLoader, arg3=CsvDir).
  Ours is (Csv, CsvDir, BootLoader, DeviceHandle). VERIFY arg1/2/3 before reorder.
- OpenFile (sub_41618e): image call `(*(Dir+8))(Dir, &NewHandle, FileName, 1, 0)` then
  sub_415d0c(IsDir, ?, ?, NewHandle). Map (Dir, FileName, infobuf, &IsDir, &Handle...) order from
  FindBootCsvWithinDirectory/FindBootCsvDirectory/GetBootInfo call sites. Ours: OpenFile(Dir, name,
  &InfoSize?, &IsDir, &Handle, ...) - check exact.
- GetFileInfo (sub_415d0c): image (OUT IsDir, OUT ?, OUT ?, File) - the IsDir out is arg1. Ours is
  GetFileInfo(File, OUT Size, OUT Info, OUT IsDir). Likely image = (OUT IsDir, OUT Info, OUT Size, File)
  or similar; confirm by the stores in sub_415d0c.
- ReadDirectory (sub_415bde): image (bufstate, ?, OUT ReadSize, Dir) - arg4=Dir (arg4+0x20=Read),
  *arg3=0 is ReadSize. Ours ReadDirectory(Dir, OUT Buffer?, OUT ReadSize, ...). Confirm.
- GetBootInfo (sub_4168b7): image (?, OUT Found, OUT BootInfo, Fs) with Fs last (arg4@rdi=Fs/root).
  Ours GetBootInfo(Fs, &BootInfo, &Found). Reorder to Fs-last + the OUT order.
- FindBootCsvWithinDirectory (sub_41629d) / FindBootCsvDirectory (sub_416659): both
  (arg1, arg2, arg3@rsi=BootInfo, arg4@rdi=Dir) - Dir is LAST in the image. Ours likely Dir-first.
- CompareCsvTargetToBootLoader (sub_416d64): image (arg1, shimname=arg2, BootLoader=arg3, CsvDir=arg4)
  per ParseCsv's call sub_416d64(_, filename, arg2, arg3). Ours (CsvDir, BootLoader, shimname?) - map.

Note the shared pattern: the image puts the primary EFI_FILE_PROTOCOL* (Dir/File/Fs) argument LAST
(arg4@rdi in BN), and OUT pointers in the middle - the opposite of our "handle-first" style.
Reordering to File/Dir-LAST is the recurring fix.

After all helpers: re-run verify-lead --all on BdsDxe; the FallbackEmulationLib functions should be
REGALLOC (wall-victim residual), not CODE-DIFF.
