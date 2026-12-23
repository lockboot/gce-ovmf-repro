# QemuFwCfgAcpiPlatform (G19) byte-gap shape

Done at goog-repro tip f6f8598a55. Conclusion: NO missing functional/security code.
The 2048 B .text gap (target .text 0xb5c0 vs built 0xadc0; .data equal) is register
allocation + helper inlining + embedded data/string tables - the parked class.

## Security logic is COMPLETE (source: OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpi.c)
- PCI _CRS whitelist: PCI_CRS_WHITELIST_MAX_ENTRIES=11, PCI_CRS_WHITELIST_ENTRY,
  PopulatePciCrsFirmwareData reads "etc/pci-crs-whitelist", validates (multiple of 8,
  count <= MAX), zeroes on malformed/absent. (built 201 / target 209, regalloc.)
- GCE loader commands: QEMU_LOADER_CMD_GCE_ADD_PCI_ROOT_STAGE1 (0x80000003) /
  STAGE2 (0x80000004), GCE_LOADER_ALLOWLIST_OFFSET {Start,End} pairs,
  STAGE1_ALLOWLIST_COUNT=4 / STAGE2 = 11-4.
- fw_cfg measurement: TpmMeasureAndLogData on downloaded data (QemuFwCfgAcpi.c:567).
- ADD_POINTER / WRITE_POINTER bounds checks (PointerSize in {1,2,4,8}, blob-size
  underflow guards) present.

## InstallQemuFwCfgTables: regalloc, NOT missing logic (the key check)
built 2005 insns / target 1909 (OURS BIGGER). Masked ratio only 0.353 with large
asymmetric difflib blocks (369-insn "target-only", 154/63 "built-only"). That is a
DESYNC ARTIFACT: difflib greedily matches the pervasive masked `callq @` /
`leaq @(%rip)` / `testb %al,%al; je @` tokens in a 2000-insn function and strands
real-but-reordered code as spurious insert/delete. Proof it is not missing: the
distinctive immediates match almost exactly between built and target -
  0x1001 (len check): 1 / 1
  0x400000 (size check): 26 / 26
  0x80000000 (DEBUG_ERROR level): 67 / 63
and the 369-block decodes to the allowlist-offset-pair patching loop
(`movl -0x4(%r12,%rdi,8); addq 0x40(%r13)`) + those same validations, all of which
our source has (the loop differs only in index-register/unroll shape: target
`,%rdi,8)` x4 vs our other `,8)` forms).

## Other non-exact
- TpmMeasureAndLogData 150/138 (ours bigger), FindPciBusInfo 11 (tiny) - regalloc.
- ProcessLibraryConstructorList 0.858 = AutoGen lib graph (lane5 class, hold).
- gEfiPciIoProtocolGuid / gEfiPciRootBridgeIoProtocolGuid / gQemuAcpiTableNotifyProtocolGuid
  = GUID data symbols, funcmatch artifacts.

## Disposition
Functionally + security complete; park the register-allocation/inlining/data residue.
No source change made (nothing to fix). Same class as TdxDxe/TdTcg2Dxe/GSetup.
Method reminder: bound target functions by true HLIL [addr,next) and verify a low
masked ratio on a big function with distinctive-immediate counts before calling it
"missing" - a growing window and raw difflib both lie here (see [[byte-exact-levers]]).
