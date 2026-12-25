import re,sys
MAP="edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64/OvmfPkg/AcpiPlatformDxe/AcpiPlatformDxe/OUTPUT/QemuFwCfgAcpiPlatform.map"
# parse lines: <vaddr> <vaddr> <size> <align> <path>:(.section.NAME)
def parse():
    syms=[]  # (name, addr, size, sectype)  sectype in {'text','rodata','data','bss','other'}
    rx=re.compile(r'^\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s+(\d+)\s+(.*):\(\.(\w+)(?:\.([A-Za-z0-9_.$]+))?\)')
    for ln in open(MAP):
        m=rx.match(ln)
        if not m: continue
        addr=int(m.group(2),16); size=int(m.group(3),16); sec=m.group(6); name=m.group(7)
        syms.append((name,addr,size,sec))
    return syms
if __name__=="__main__":
    syms=parse()
    sects={}
    for n,a,s,sec in syms: sects[sec]=sects.get(sec,0)+1
    print("section counts:",sects)
    # text symbols around Install
    ts=sorted([x for x in syms if x[3]=='text'],key=lambda x:x[1])
    for n,a,s,sec in ts:
        if 0x6000<=a<=0x9200 and n: print("TEXT %#07x +%#06x %s"%(a,s,n))
