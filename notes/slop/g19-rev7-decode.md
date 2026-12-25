# G19 follow-up (fwcfg-repro): InstallQemuFwCfgTables / GetPciInfo decode

Target = images/gce-ovmf-tdx-624ac419.fd, QemuFwCfgAcpiPlatform, addresses are .text RVAs
(HLIL: work/lane3/hlil/QemuFwCfgAcpiPlatform.txt, +0x400000). Extracted listings next to this
file: tgt-GetPciInfo.s, tgt-InstallQemuFwCfgTables.s, tgt-PopulatePciCrsFirmwareData.s,
hlil-406883.txt (InstallQemuFwCfgTables), hlil-InstallQemuFwCfgTables.txt (= GetPciInfo, misnamed).

## Correction to lane3's fact sheet
The `subq $0x68` / AllocatePool(8) / ReallocatePool function at t:0x662b is GetPciInfo (out of
line in the image), not InstallQemuFwCfgTables. gapaudit paired it with our InstallQemuFwCfgTables
because ours inlined GetPciInfo. InstallQemuFwCfgTables is t:0x6883-0x8994, frame 0x168, and reads
etc/table-loader size-first with QemuFwCfgFindFile exactly as upstream does.

## Function map (target)
- 0x632e GetRootBridgeConfiguration (name ours): SysV, extern. HandleProtocol(RootBridgeIo) then
  RootBridgeIo->Configuration.
- 0x6367 ParseBridgeDescriptor (case order MEM(32 then 64), IO, BUS; no CC gating on the DEBUG).
- 0x6453 ApplyPcdWindowOverrides (no CC gating on the DEBUG).
- 0x662b GetPciInfo (EFIAPI, extern, OUT INT32 *Count): AllocateZeroPool(8) handle buffer,
  LocateHandle(ByProtocol, RootBridgeIo); on EFI_BUFFER_TOO_SMALL DEBUG "PCI: Buffer too small",
  ReallocatePool(8, size, buf) and retry. Error or zero handles: *Count=0, free handles, NULL.
  AllocateZeroPool(n*0x28) (no NULL check). Per handle: helper; per descriptor: DEBUG,
  ParseBridgeDescriptor. Any failure: count 0, bus array freed, pointer still returned (r12 not
  cleared, t:0x6838-0x6847). Allocation failure of the handle buffer / realloc: *Count=0, NULL,
  no free.
- 0x6883 InstallQemuFwCfgTables: FindFile; size%0x80 check; GetPciInfo -> NULL: DEBUG_ERROR
  "Unable to get PCI INFO\n", return EFI_OUT_OF_RESOURCES; then upstream flow. GCE switch cases:
  AddPciHoles, Stage1, Stage2, CompareOnly, DumpBytes (all inlined). Second pass = upstream
  (InstallAcpiTable error -> rollback, t:0x7faf -> 0x8916 -> 0x882f). After FreeLoader:
  FreePool(PciBusInfo); ASSERT(!EFI_ERROR(Status) || CompareOnly) (line 0x9e7).
- 0x89f4 PopulatePciCrsFirmwareData: NumEntries is INT32.
- 0x8caf FindPciBusInfo: STATIC EFIAPI (UINT16 Bus, Info, INT32 Count).
- 0x8cd8 FilterPciCrsWhitelist: STATIC SysV (Whitelist, Bus); empty entry zeroes both fields
  (andq $0 at 8 bytes).

## Handler semantics (image)
- CompareOnly (Flags & BIT1): CompareOnly=TRUE, DEBUG, jump to the rollback/teardown path
  (t:0x8337/0x8575 -> 0x85c8): undo WritePointers, free all blobs, no tables installed, return
  EFI_PROTOCOL_ERROR (r15), end ASSERT suppressed.
- AddPciHoles / Stage1 bounds checks are `Size < Off || Size - N < Off`, with an extra
  `Size < 0x21` check between the 64-bit End and Length checks (not decoded what it means).
- Stage1: bus not found -> DEBUG_ERROR "Unable to find bus %d\n", EFI_PROTOCOL_ERROR. Dup via bit0
  of byte +0x20. No checks on Window16/allowlist offsets. Writes with CopyMem. 64-bit presence =
  Bus->Window64Base != 0 (t:0x7046). Populate, Filter, 4 allowlist entries via CopyMem, bit0 set.
- Stage2: same not-found/dup (bit1); no offset checks; Populate, Filter, entries 4..10 via
  CopyMem; bit1 set.
- DumpBytes: struct is {File, Offset, Length}. Range check `Size < Length || Size - Length <
  Offset` -> DEBUG_ERROR "%a: invalid checksum range in \"%a\"\n", EFI_PROTOCOL_ERROR. Signature
  print, 8 bytes per line "0x%02x, ..." while Index < End-7 (INT32), then one partial line using
  the format string suffix &Fmt[(8-(End-Index))*8] with 8 byte arguments.

## Remainder (not done: register allocation / block layout)
InstallQemuFwCfgTables: 1911 vs 1930 insns, order-free masked multiset differs by 32/51, mostly
string-lea tail merging of error DEBUGs, LICM of the two jump-table addresses, and error-block
placement (target falls through on success, ours on error). PopulatePciCrsFirmwareData: same
logic, different callee-saved register set and valid-path placement. ApplyPcdWindowOverrides:
operand order of the cmov chain.

Tools (workspace): tools/shapediff.py (register/stack-masked difflib diff with strings),
tools/shapeset.py (order-free masked multiset), tools/shaperank.py, tools/fwcfg-iter.sh.
