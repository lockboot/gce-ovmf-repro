#!/usr/bin/env python3
"""Library link order of the target vs ours: where each built function sits in the target.

usage: funcorder.py <target.s> <built.s> <built.map> [--libs]

For every function in the built linker map, finds the exact (address-normalized) instruction
sequence in the target listing and records the target address. Prints the functions in target
order with their built address and the library (.lib) they come from, so a library linked at a
different position, or a function the target does not have, stands out. Functions under 5
instructions are not placed (they match anywhere). With --libs, prints only
the sequence of libraries in target order next to the sequence in our build.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asmdiff import norm  # noqa: E402

OBJ = re.compile(r"^\s+[0-9a-f]+\s+[0-9a-f]+\s+[0-9a-f]+\s+\d+\s+.*/OUTPUT/([^/(]+)\(([^)]+)\):\(\.text\.")
SYM = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+1\s+([A-Za-z_]\w*)$")


def funcs(mapfile):
    out, lib = [], "?"
    for line in open(mapfile):
        m = OBJ.match(line)
        if m:
            lib = m[1]
            continue
        m = SYM.match(line)
        if m and int(m[2], 16):
            out.append((m[3], int(m[1], 16), int(m[2], 16), lib))
    return out


def listing(path):
    return [(int(addr, 16), ins) for ins, addr in norm(path)]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 3:
        sys.exit(__doc__)
    tgt, blt = listing(args[0]), listing(args[1])
    tnorm = [t for _, t in tgt]
    baddr = {a: i for i, (a, _) in enumerate(blt)}
    found = []
    for name, addr, size, lib in funcs(args[2]):
        i = baddr.get(addr)
        if i is None:
            continue
        j = i
        while j < len(blt) and blt[j][0] < addr + size:
            j += 1
        seq = [t for _, t in blt[i:j]]
        hit = None
        if len(seq) >= 5:  # tiny bodies (retq, xor/ret) match anywhere
            for k in range(len(tnorm) - len(seq) + 1):
                if tnorm[k] == seq[0] and tnorm[k:k + len(seq)] == seq:
                    hit = tgt[k][0]
                    break
        found.append((hit, addr, name, lib))
    placed = sorted(f for f in found if f[0] is not None)
    if "--libs" in sys.argv:
        def runs(items):
            out = []
            for lib in items:
                if not out or out[-1] != lib:
                    out.append(lib)
            return out
        t = runs(l for _, _, _, l in placed)
        b = runs(l for _, _, _, l in sorted(found, key=lambda f: f[1]))
        for k in range(max(len(t), len(b))):
            print(f"{t[k] if k < len(t) else '':45} {b[k] if k < len(b) else ''}")
        return
    for hit, addr, name, lib in placed:
        print(f"t:{hit:#07x} b:{addr:#07x} {name:45} {lib}")
    for hit, addr, name, lib in found:
        if hit is None:
            print(f"t:   none b:{addr:#07x} {name:45} {lib}")


if __name__ == "__main__":
    main()
