#!/usr/bin/env python3
"""Reverse-rename anchored per-function diff. usage: rrdiff.py MOD FN [map]"""
import sys, difflib, re, collections
sys.path.insert(0,"tools")
from asmdiff import norm
from funcmatch import funcs
MOD, FN = sys.argv[1], sys.argv[2]
D="out/clang-llvmorg-24-init-211-g4584a648-1/diff"
mapf = sys.argv[3] if len(sys.argv)>3 else f"out/clang-llvmorg-24-init-211-g4584a648-1/{MOD}.map"
t=norm(f"{D}/{MOD}.tgt.s"); b=norm(f"{D}/{MOD}.built.s")
tins=[x for x,_ in t]
body=None
for name,addr,size in funcs(mapf):
    if name==FN:
        body=[x for x,a in b if addr<=int(a,16)<addr+size]; break
if not body: sys.exit(f"{FN} not found")
n=len(body)
# best window across the whole target by sampling candidate starts where tins[i]==body[0..3]
best=(0.0,0)
cand=set()
for anchor in body[:4]:
    for i,x in enumerate(tins):
        if x==anchor: cand.add(max(0,i))
for i in cand:
    r=difflib.SequenceMatcher(None,tins[i:i+n],body,autojunk=False).ratio()
    if r>best[0]: best=(r,i)
wi=best[1]
win=tins[wi:wi+n]
sm=difflib.SequenceMatcher(None,win,body,autojunk=False)
print(f"# {FN}: n={n} best-win ratio {best[0]:.3f} at tgt 0x{t[wi][1]} matching {sum(x.size for x in sm.get_matching_blocks())}/{n}")
regs=re.compile(r"%r[a-z0-9]+|%e[a-z0-9]+|%[abcd][xlh]|%[sb]pl?|%[sd]il?")
pairs=collections.Counter()
for tag,i1,i2,j1,j2 in sm.get_opcodes():
    if tag=='replace' and (i2-i1)==(j2-j1):
        for a,c in zip(win[i1:i2],body[j1:j2]):
            ra,rc=regs.findall(a),regs.findall(c)
            if len(ra)==len(rc):
                for x,y in zip(ra,rc):
                    if x!=y: pairs[(x,y)]+=1
if pairs: print("# reg subs (tgt->built):", dict(pairs.most_common(10)))
for line in difflib.unified_diff(win,body,"TGT","BUILT",lineterm="",n=1):
    print(line)
