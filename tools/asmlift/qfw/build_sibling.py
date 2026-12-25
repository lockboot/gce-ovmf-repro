F='edk2/OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpi.c'
OUT='edk2/OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpiAsm.c'
BODY='work/asmlift/qfw_body.txt'
raw=open(F,'rb').read()
nl=b'\r\n' if b'\r\n' in raw else b'\n'
lines=raw.split(nl)   # lines[i] == original line i+1
# functions to force-keep (asm references them; they are separate symbols in the image)
USED_NAME_LINES={1703}  # only GetPciInfo (must emit BEFORE Install); the 8 after-Install helpers are deferred via the end-of-file ref table
def ann(i, attr):
    # prepend attribute on the (1-based) line i, line-neutral
    lines[i-1]=attr.encode()+b' '+lines[i-1]
for ln in USED_NAME_LINES: ann(ln,'__attribute__((used))')
ann(2073,'__attribute__((naked))')   # on EFI_STATUS line of Install
# replace body: original lines 2079..2441 (between { at 2078 and } at 2442)
bodytext=open(BODY).read().split('\n')
asm=['  __asm__ volatile (']+bodytext+['  );']
asm_b=[s.encode() for s in asm]
new = lines[:2078]            # lines 1..2078 (includes '{' at 2078)
new += asm_b
new += lines[2441:]           # line 2442 '}' .. end
# prepend pragma + #line 1
header=[b'#pragma GCC diagnostic ignored "-Wunused-function"', b'#line 1 "QemuFwCfgAcpi.c"']
TABLE=[
 b'',
 b'// (ours) emission-order anchor. These 8 static helpers are referenced only by',
 b'// InstallQemuFwCfgTables\' naked asm body, which clang cannot see; without a visible',
 b'// reference they would be dropped, and with __attribute__((used)) at their definitions',
 b'// they would be created (and emitted) before Install. Referencing them here, after Install,',
 b'// defers their IR creation to end-of-TU so they emit AFTER Install in this table\'s order,',
 b'// matching the image. The table is llvm.used (kept in the object) but -fdata-sections puts it',
 b'// in its own section that nothing references, so --gc-sections drops it (no image bytes).',
 b'STATIC VOID *CONST mQfwAsmHelperRefs[] __attribute__ ((used)) = {',
 b'  (VOID *)BlobCompare, (VOID *)BlobKeyCompare, (VOID *)PointerCompare,',
 b'  (VOID *)ReleaseAllocationsRestrictedTo32Bit, (VOID *)AsciiStringCompare,',
 b'  (VOID *)PopulatePciCrsFirmwareData, (VOID *)FindPciBusInfo, (VOID *)FilterPciCrsWhitelist',
 b'};',
]
new = header + new + TABLE
open(OUT,'wb').write(nl.join(new))
print("wrote",OUT, "lines:",len(new))
