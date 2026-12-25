#!/usr/bin/env python3
"""Derive the TARGET .rodata symbol order for a module, to drive a symbol-ordering-file.

For each .rodata symbol in our .map (addr < 0x8000), find its offset in the target .efi:
  - value-match the symbol's bytes (unique in the target) when size >= 2 and not all-zero;
  - zero/ambiguous 1-byte PCDs are passed on a known rip-ref map (NAME->target-addr) given on argv.

Prints our order and target order (by target offset) side by side.

usage: rodata_order.py OUR.map OUR.efi TGT.efi [NAME=0xADDR ...]
"""
import re, sys

mapf, ourf, tgtf = sys.argv[1:4]
override = {}
for a in sys.argv[4:]:
    k, v = a.split('=')
    override[k] = int(v, 16)

our = open(ourf, 'rb').read()
tgt = open(tgtf, 'rb').read()

# section line: "<va> <lma> <size> <align> <path>(obj):(.rodata.<name>)"; next line is bare symbol.
sec_re = re.compile(r'^\s*([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+\S*\(\.rodata\.([A-Za-z0-9_]+)\)\s*$')
syms = []  # (va, size, name)
for ln in open(mapf):
    m = sec_re.match(ln)
    if m:
        va = int(m.group(1), 16); size = int(m.group(2), 16); name = m.group(3)
        if va < 0x8000:
            syms.append((va, size, name))
syms.sort()

def find_tgt(va, size, name):
    if name in override:
        return override[name], 'override'
    val = our[va:va+size]
    if size >= 2 and any(b for b in val):
        i = tgt.find(val)
        if i >= 0 and tgt.find(val, i+1) < 0:
            return i, 'value'
        if i >= 0:
            return i, 'value?NONUNIQUE'
    return None, 'unresolved'

rows = []
print(f"{'OUR_VMA':>8} {'SIZE':>5} {'TGT_OFF':>8}  METHOD        SYMBOL")
for va, size, name in syms:
    t, how = find_tgt(va, size, name)
    ts = f"{t:x}" if t is not None else "--"
    print(f"{va:8x} {size:5d} {ts:>8}  {how:12}  {name}")
    if t is not None:
        rows.append((t, name))
print("\n=== TARGET .rodata order (by target offset) ===")
for t, name in sorted(rows):
    print(f"  {t:8x}  {name}")
