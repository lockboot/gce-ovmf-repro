#!/usr/bin/env python3
"""Masked per-function diff of target vs built, by function name.

usage: fnbyname.py <Module> <Function>... [--snap SNAP]

Run from the repo root after `make fnmatch MOD=<Module>` (it needs out/<snap>/diff/<Module>.{tgt.s,built.s,fn}
and out/<snap>/<Module>.map). Finds the function's address range in our build from the linker map and in the
target from the function layout: it runs tools/funcorder.py to get every exact-matched function's target
address, maps the function across by the offset of the nearest preceding exact match (or uses
funcmatch.py's estimate when there is none), and ends the target range at the next known function start.
Then runs tools/fndiff.sh on that pair and prints the result. The target range is an estimate: if fndiff
shows a long run of unmatched instructions at either end, the bounds are off (check against the target
disassembly).
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    args = sys.argv[1:]
    snap = "clang-llvmorg-24-init-211-g4584a648-1"
    if "--snap" in args:
        i = args.index("--snap")
        snap = args[i + 1]
        del args[i:i + 2]
    if len(args) < 2:
        sys.exit(__doc__)
    mod, names = args[0], args[1:]
    out = f"out/{snap}"
    tgt_s, built_s, fnfile, mapfile = (f"{out}/diff/{mod}.tgt.s", f"{out}/diff/{mod}.built.s",
                                       f"{out}/diff/{mod}.fn", f"{out}/{mod}.map")
    order = subprocess.run([sys.executable, "-I", os.path.join(HERE, "funcorder.py"), tgt_s, built_s, mapfile],
                           capture_output=True, text=True, check=True).stdout
    known = []      # (target addr, built addr) of exact matches
    starts = set()  # every known target function start
    for line in order.splitlines():
        m = re.match(r"t:\s*0x([0-9a-f]+) b:0x([0-9a-f]+) ", line)
        if m:
            known.append((int(m.group(1), 16), int(m.group(2), 16)))
            starts.add(int(m.group(1), 16))
    estimate = {}
    for line in open(fnfile):
        m = re.search(r"^\S+\s+(\S+)\s+\(.*target ~0x([0-9a-f]+)\)", line)
        if m:
            estimate[m.group(1)] = int(m.group(2), 16)
    built = {}
    for line in open(mapfile):
        p = line.split()
        if len(p) == 5 and re.match(r"^[0-9a-f]+$", p[0]) and re.match(r"^[0-9a-f]+$", p[2]):
            built.setdefault(p[4], (int(p[0], 16), int(p[2], 16)))
    known.sort(key=lambda k: k[1])
    for name in names:
        if name not in built:
            print(f"===== {name}: not in the built map")
            continue
        bs, bz = built[name]
        prev = [k for k in known if k[1] <= bs]
        if prev:
            t = prev[-1][0] + (bs - prev[-1][1])
        elif name in estimate:
            t = estimate[name]
        else:
            print(f"===== {name}: no target estimate")
            continue
        later = sorted(x for x in starts if x > t)
        te = later[0] if later else t + bz
        res = subprocess.run(["bash", os.path.join(HERE, "fndiff.sh"), f"{out}/diff/tgt/{mod}.efi",
                              f"{out}/{mod}.efi", "%x" % t, "%x" % te, "%x" % bs, "%x" % (bs + bz)],
                             capture_output=True, text=True)
        print(f"===== {name}  target {t:#x}-{te:#x}  built {bs:#x}-{bs + bz:#x}")
        print(res.stdout, end="")


if __name__ == "__main__":
    main()
