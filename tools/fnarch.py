#!/usr/bin/env python3
"""B110 per-function drill: track a named function across releases vs the target.

usage: fnarch.py <target.s> <archmx_workdir> <timeline.txt> <releases_dir> <Module> \
                  <FnName:targetaddr:ninsns> ...

<target.s> is the full target-module disassembly (from `make fnmatch`, out/<snap>/diff/<Module>.tgt.s).
For each function spec, extracts the target's masked instruction window (branch/rip + bare immediates
masked, same masking as reldiff) of length <ninsns> starting at <targetaddr>. Then for every release
it looks in the reldiff cache (archmx_workdir/<hash12>/a/<Module>.s = that release's disassembly) for
an exact contiguous occurrence of that masked window:
  EXACT  the window appears verbatim -> the function is byte-identical (mod addressing/immediates)
         to the target's in that release.
  r=0.xx otherwise, best difflib ratio of the window against the release's instruction stream.
  ident  the module was byte-identical to the target in that release (reldiff cached nothing) ->
         every function trivially EXACT.
Prints a function x release table. Pure Python over cached .s; no Docker.
"""
import os
import re
import sys
import difflib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asmdiff import norm  # noqa: E402

IMM = re.compile(r"\$0x[0-9a-f]+")


def mask(pairs):
    return [IMM.sub("$I", ins) for ins, a in pairs]


def window(target_s, addr, n):
    """Masked instruction list: n instructions starting at the first addr >= `addr`."""
    pairs = norm(target_s)
    for i, (ins, a) in enumerate(pairs):
        if int(a, 16) >= addr:
            return [IMM.sub("$I", x) for x, _ in pairs[i:i + n]]
    return []


def find_exact(hay, needle):
    """True if `needle` appears as a contiguous sublist of `hay`."""
    if not needle:
        return False
    n = len(needle)
    first = needle[0]
    for i in range(len(hay) - n + 1):
        if hay[i] == first and hay[i:i + n] == needle:
            return True
    return False


def main():
    target_s, wd, timeline, reldir, module = sys.argv[1:6]
    specs = []
    for s in sys.argv[6:]:
        name, addr, n = s.split(":")
        specs.append((name, int(addr, 16), int(n)))

    windows = {name: window(target_s, addr, n) for name, addr, n in specs}

    # ordered releases from timeline; map short->full via reldir
    full = {}
    for fn in os.listdir(reldir):
        m = re.fullmatch(r"([0-9a-f]{96})\.fd", fn)
        if m:
            full[m.group(1)[:16]] = m.group(1)
    rels = []
    for ln in open(timeline):
        p = ln.split()
        if len(p) >= 4 and re.fullmatch(r"[0-9a-f]{16}", p[3]) and p[3] in full:
            rels.append((p[0], p[1], full[p[3]]))

    rows = []
    for date, cl, h in rels:
        s_path = os.path.join(wd, h[:12], "a", module + ".s")
        if not os.path.exists(s_path):
            rows.append((date, cl, h, {name: "ident" for name, _, _ in specs}))
            continue
        hay = mask(norm(s_path))
        cell = {}
        for name, _, _ in specs:
            w = windows[name]
            if find_exact(hay, w):
                cell[name] = "EXACT"
            else:
                sm = difflib.SequenceMatcher(None, w, hay, autojunk=False)
                cell[name] = f"{sm.ratio():.2f}"
        rows.append((date, cl, h, cell))

    names = [name for name, _, _ in specs]
    print(f"module {module}; target windows: "
          + ", ".join(f"{n}={len(windows[n])}i" for n in names))
    w = max(12, max(len(n) for n in names))
    print(f"{'date':10} {'cl':>11} {'hash':12}  " + "  ".join(n[:16].rjust(16) for n in names))
    for date, cl, h, cell in rows:
        print(f"{date:10} {cl:>11} {h[:12]}  " + "  ".join(cell[n].rjust(16) for n in names))


if __name__ == "__main__":
    main()
