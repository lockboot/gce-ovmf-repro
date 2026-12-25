> Correction (G19 rev 7): the growing-buffer function at t:0x662b is GetPciInfo (out of line in the image), not the loader read; InstallQemuFwCfgTables (t:0x6883) reads etc/table-loader size-first as upstream. See notes/slop/g19-rev7-decode.md.

# QemuFwCfgAcpiPlatform (G19) -- InstallQemuFwCfgTables structural gap (handoff to the deep-dive lane)

Status: reconstruction fact-sheet for a fresh reconstruction of InstallQemuFwCfgTables. Our G19
version is functionally equivalent but structurally different from the image, so the module is
"remaining" until the rewrite lands. Source: OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpi.c (our tree).

## Numbers (built on goog-repro 2563d6e630; target = image)
- compare: target=48000 built=47552 (-448 B), ndiff=44909 (~93%), first diff 0x9c (PE header).
- gapaudit: tgt 9944 / built 9842, ms net +102, OWN net +29 (target 1348 / built 1319),
  CLOSURE net +73, anchored 133/183.
- Top own gaps: InstallQemuFwCfgTables net +43 (built b:0x65a2; target t:0x662b-0x8985; ~2039 insns),
  PopulatePciCrsFirmwareData net +8 (built b:0x88c1; target t:0x89f4-0x8cad; ~201 insns).

## The core structural difference (NOT register allocation -- it diverges at instruction 1 after the prologue)
InstallQemuFwCfgTables reads the QEMU fw_cfg "loader" blob two different ways:
- IMAGE (target): 8 callee-saved pushes, then a SMALL frame `subq $0x68,%rsp`; `movq %rcx,%rsi`;
  stores 8 to a local; `AllocatePool(8)` (pushq $8; popq %rcx; call); loads a global at 0xb958;
  then GROWS the buffer with ReallocatePool as it reads. I.e. a growing-buffer read.
- OURS: 8 pushes, then a BIG frame `subq $0x178,%rsp`; `movq %rcx,%r12`; `QemuFwCfgFindFile(name,
  &size,&...)` (leaq string 0x936a; leaq 0xbc(rsp); leaq 0xa0(rsp); call 0x366d); `AllocatePool(FwCfgSize)`
  at QemuFwCfgAcpi.c:2104. I.e. a size-first read (find the file, learn the size, allocate once).
This single algorithmic choice cascades through the whole 2039-insn function, which is why net is
only +43 but ndiff is 93%. Our frame is 0x178 vs the image's 0x68 (we spill the FindFile buffers).

## The "library closure" (+73) is DOWNSTREAM, not an independent missing lib
The largest unattributed target gap, t:0xcf8-0xd4e (30 insns), IS ReallocatePool: pushq r15/r14/rbx;
save args; call (AllocatePool); if old ptr & newsize ok, CopyMem(min(old,new)) (cmovbq r15,r14),
then FreePool(old); return new ptr. The image calls it because of the growing-buffer read; we do not
link it because our size-first code never calls it. So reproduce the read algorithm first and the
closure follows -- do not try to add ReallocatePool as a standalone lib edge.

## Recommended approach for the rewrite
Rewrite InstallQemuFwCfgTables (and check PopulatePciCrsFirmwareData) to the image's growing-buffer
pattern: AllocatePool(8) seed + ReallocatePool growth while streaming the loader, dropping the
QemuFwCfgFindFile size-first path and the 0x178 stack buffers. Then re-diff against t:0x662b-0x8985.
G19's PCI-record design (see notes/g19-pci-record-design.md / PATCHES G19 rev 5) stays; this is about
how the loader blob is read into memory, upstream of the record parsing.

(Reconstruction facts only. Branch had no QemuFwCfg edits; this is analysis for the fresh lane.)
