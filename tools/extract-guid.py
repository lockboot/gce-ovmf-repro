#!/usr/bin/env python3
"""Extract every copy of the named modules from an .fd as <Name>_<file-guid>.efi (modules with
several FFS copies, e.g. CpuMpPei/CpuDxe, which extract-modules.py overwrites).
usage: extract-guid.py <fd> <outdir> <Name>...  (run from the workspace root)"""
import sys,uuid,importlib.util,os
sys.argv=[sys.argv[0]]+sys.argv[1:]
spec=importlib.util.spec_from_file_location("x","tools/extract-modules.py"); x=importlib.util.module_from_spec(spec); spec.loader.exec_module(x)
fd,out=sys.argv[1],sys.argv[2]; want=sys.argv[3:]
b=x.load(fd)
for o,s,t in x.files(b):
    d=b[o:o+s]; n=pe=None
    for k,c in x.secs(d):
        if k==0x15: n=c.decode('utf-16-le').rstrip('\0')
        if k in(0x10,0x12): pe=c
    if n in want and pe:
        g=str(uuid.UUID(bytes_le=bytes(d[:16])))
        open(f'{out}/{n}_{g}.efi','wb').write(pe); print(n,g,len(pe))
