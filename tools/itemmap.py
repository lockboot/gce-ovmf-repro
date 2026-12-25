#!/usr/bin/env python3
"""itemmap.py - ordered .rodata/.data item map for a module, target vs built.

Our symbols come from the lld .map (name+vma+size). Target item positions are
derived by pairing rip-relative data references by their order of appearance in
the instruction stream (functions are near-byte-exact, so the Nth data ref in
ours corresponds to the Nth in target). Prints the two ordered symbol lists and
a diff, so you can see which items move / appear / disappear.

Usage: itemmap.py OUR.map OUR.s TGT.s [LOW] [HIGH]
  LOW/HIGH bound the data region of interest (hex), default 0x6000..0x20000.
"""
import re, sys

mapf, ours, tgts = sys.argv[1], sys.argv[2], sys.argv[3]
LOW = int(sys.argv[4], 16) if len(sys.argv) > 4 else 0x6000
HIGH = int(sys.argv[5], 16) if len(sys.argv) > 5 else 0x20000

# --- our symbols from .map: a bare-identifier line after the numeric columns ---
sym_re = re.compile(r'^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+([A-Za-z_]\S*)\s*$')
our_syms = []  # (vma, size, name)
for ln in open(mapf):
    m = sym_re.match(ln)
    if not m:
        continue
    vma = int(m.group(1), 16); size = int(m.group(2), 16); name = m.group(3)
    if LOW <= vma < HIGH:
        our_syms.append((vma, size, name))
our_syms.sort()

# --- rip data refs in appearance order (addr of the referenced datum) ---
ref_re = re.compile(r'#\s*0x([0-9a-f]+)')
def datarefs(path):
    out = []
    for ln in open(path):
        m = ref_re.search(ln)
        if not m:
            continue
        a = int(m.group(1), 16)
        if LOW <= a < HIGH:
            out.append(a)
    return out

our_refs = datarefs(ours)
tgt_refs = datarefs(tgts)

# Build our_addr -> tgt_addr by appearance-order pairing, bailing region-by-region.
# We align on the shared head; a length mismatch is reported.
pair = {}
n = min(len(our_refs), len(tgt_refs))
for i in range(n):
    o, t = our_refs[i], tgt_refs[i]
    # keep the first (most common) mapping for each our addr
    pair.setdefault(o, {}).setdefault(t, 0)
    pair[o][t] += 1

def best(o):
    if o not in pair:
        return None
    return max(pair[o].items(), key=lambda kv: kv[1])[0]

print(f"# our data refs={len(our_refs)} tgt data refs={len(tgt_refs)} (region {LOW:#x}..{HIGH:#x})")
print(f"# our symbols in region: {len(our_syms)}")
print()
print(f"{'OUR_VMA':>8} {'SIZE':>5} {'TGT_VMA':>8} {'DELTA':>6}  SYMBOL")
prev_delta = None
for vma, size, name in our_syms:
    t = best(vma)
    if t is None:
        print(f"{vma:8x} {size:5d} {'--':>8} {'?':>6}  {name}   (no code ref)")
    else:
        d = t - vma
        mark = '' if d == prev_delta else '  <== delta step'
        print(f"{vma:8x} {size:5d} {t:8x} {d:+6d}  {name}{mark}")
        prev_delta = d
