#!/usr/bin/env python3
"""clusterdrift.py: slot-bracketed size/drift table for a run of functions in one module (default: the BdsDxe
FallbackEmulationLib cluster).
(ours; method agreed with lane3.) Order is 100%, so the two sides share function order. Anchor on
functions whose prologue is byte-stable (the byte-exact interleaved fns + the unchanged-prologue
non-exacts) by searching the target .text IN THE CLUSTER REGION for the built prologue. A function
with a changed prologue (NOMATCH) gets its image start from the previous resolved function's image
end (prev image start + prev built size, exact fns being same size). dsize per function = built
slot - image slot, where slot = next function start - this start; bracketed by two resolved
anchors it is reliable even when own-size (prologue..ret) desyncs. Built size from .map.
usage: python3 -I tools/clusterdrift.py <snap> [MODULE] [fn1,fn2,...]
MODULE defaults to BdsDxe with the FallbackEmulationLib cluster list; for another module pass the
module name and its cluster functions in .text order (e.g. SecurityStubDxe
Tcg2MeasureGptTable,Tcg2MeasurePeImage,<next exact fn>). End the list with an exact function so the
last non-exact one is bracketed."""
import sys,re,struct
SNAP=sys.argv[1]; D=f"out/{SNAP}"
MOD=sys.argv[2] if len(sys.argv)>2 else "BdsDxe"
NAMES=sys.argv[3].split(",") if len(sys.argv)>3 else ["ReadFileToNewBuffer","OpenFile","FindBootCsvWithinDirectory","FindBootCsvDirectory",
 "GetBootInfo","BuildCsvTargetPath","CompareCsvTargetToBootLoader","ParseCsvAndAddBootOption",
 "ProcessCsv","EmulateFallbackShim","PvUefiQueryFallbackEmulation"]
import os
if not os.path.exists(f"{D}/diff/tgt/{MOD}.efi"):
    sys.exit(f"missing {D}/diff/tgt/{MOD}.efi: run `make asmdiff MOD={MOD}` first")
tgt=open(f"{D}/diff/tgt/{MOD}.efi","rb").read(); blt=open(f"{D}/{MOD}.efi","rb").read(); mp=open(f"{D}/{MOD}.map").read()
pe=struct.unpack_from('<I',tgt,0x3c)[0]; opt=struct.unpack_from('<H',tgt,pe+20)[0]; so=pe+24+opt
vs,va,rs,ro=struct.unpack_from('<IIII',tgt,so+8)
def r2f(rva): return ro+(rva-va)
def bfn(n):
    m=re.search(r'([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+'+n+r'\b',mp)
    return (int(m[1],16),int(m[2],16)) if m else (None,None)
bs=[(n,)+bfn(n) for n in NAMES]
lo=min(s for _,s,_ in bs); hi=max(s+z for _,s,z in bs)+0x60
region=tgt[r2f(lo):r2f(hi)]  # target bytes over the cluster RVA window
# resolve target start of each fn: region-constrained prologue search; else chain from prev
tstart=[None]*len(bs); resolved=[False]*len(bs)
for i,(n,s,z) in enumerate(bs):
    pro=blt[r2f(s):r2f(s)+18]
    idx=region.find(pro)
    if idx>=0 and region.count(pro)==1:
        tstart[i]=lo+idx; resolved[i]=True
# chain NOMATCH from previous resolved (prev image end = prev tstart + prev built size)
for i in range(len(bs)):
    if tstart[i] is None and i>0 and tstart[i-1] is not None:
        tstart[i]=tstart[i-1]+bs[i-1][2]
print("%-30s | b_start  bsize | t_start   res | b_slot t_slot | dsize"%"fn")
for i,(n,s,z) in enumerate(bs):
    nb=bs[i+1][1] if i+1<len(bs) else None
    nt=tstart[i+1] if i+1<len(bs) else None
    bslot=(nb-s) if nb else None; tslot=(nt-tstart[i]) if (nt and tstart[i]) else None
    dsize=(bslot-tslot) if (bslot is not None and tslot is not None) else None
    print("%-30s | 0x%-5x 0x%-4x | %-9s %s | %-6s %-6s | %s"%(
        n, s or 0, z or 0, ('0x%05x'%tstart[i]) if tstart[i] else '?', 'Y' if resolved[i] else 'c',
        ('0x%x'%bslot) if bslot is not None else '?', ('0x%x'%tslot) if tslot is not None else '?',
        ('%+#x'%dsize) if dsize is not None else '?'))
net=sum((bs[i+1][1]-bs[i][1])-(tstart[i+1]-tstart[i]) for i in range(len(bs)-1) if tstart[i] and tstart[i+1] and bs[i+1][1])
print("cluster NET dsize (sum of slot deltas) = %+#x"%net)
