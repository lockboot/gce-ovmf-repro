#!/usr/bin/env python3
"""Dump/compare the real library link order from each module's genmake output.

The oracle is <Module>/OUTPUT/static_library_files.lst, written by `make genmake`
(AutoGen only, ~4s, no compile). Each line is a .../OUTPUT/<Lib>.lib path; the
file order IS the link order that decides .text layout.

usage:
  tools/genorder.py lst <Module>...         print each module's .lst lib order
  tools/genorder.py all                      print the lib order of every module
  tools/genorder.py target <Module>          derive the target's lib order from the
                                             binary (our .map symbol->lib + the
                                             built->target function pairing)
  tools/genorder.py diff <Module>...         our .lst order vs the target order,
                                             as the LCS alignment (markers < > |)

Run `make genmake` first (and `make fnmatch MOD=<Module>` for target/diff, which
needs the module's .tgt.s/.built.s/.map in the OUT dir).
"""
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64")
OUT = os.path.join(ROOT, "out/clang-llvmorg-24-init-211-g4584a648-1")


def lib_of(path):
    """BASE_NAME of a .lib path (the instance name, e.g. DxeMemEncryptSevLib)."""
    return os.path.basename(path).rsplit(".lib", 1)[0]


def lst_path(module):
    hits = glob.glob(f"{BUILD}/**/{module}/{module}/OUTPUT/static_library_files.lst", recursive=True)
    return hits[0] if hits else None


def lst_order(module):
    """Ordered list of library instance names from the module's .lst (link order)."""
    p = lst_path(module)
    if not p:
        return None
    return [lib_of(l.strip()) for l in open(p) if l.strip()]


def all_modules():
    out = {}
    for p in glob.glob(f"{BUILD}/**/OUTPUT/static_library_files.lst", recursive=True):
        m = re.search(r"/([^/]+)/\1/OUTPUT/static_library_files\.lst$", p)
        if m:
            out[m.group(1)] = [lib_of(l.strip()) for l in open(p) if l.strip()]
    return out


# ---- target lib order from the binary (our .map for symbol->lib, funcmatch pairing) ----
def norm_lines(path):
    rows = []
    for raw in open(path):
        m = re.match(r"\s*([0-9a-f]+):\s+(.*)", raw)
        if not m:
            continue
        addr = int(m.group(1), 16)
        ins = re.sub(r"#.*", "", m.group(2))
        ins = re.sub(r"0x[0-9a-f]+ <[^>]*>", "@", ins)   # mask rip targets
        ins = re.sub(r"\b0x[0-9a-f]+\b", "i", ins).strip()
        rows.append((addr, ins))
    return rows


def map_funcs(mapfile):
    """addr -> (name, lib) for every function symbol in the linker map."""
    funcs = {}
    lib = None
    for line in open(mapfile):
        m = re.search(r"/([A-Za-z0-9_]+)\.lib\(", line)
        if m:
            lib = m.group(1)
        m = re.match(r"\s*([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s+\d+\s+([A-Za-z_]\w+)\s*$", line)
        if m:
            funcs[int(m.group(1), 16)] = (m.group(4), lib)
    return funcs


def target_order(module):
    """First-occurrence library order in the target binary.

    For each built function >=5 insns, find its (address-normalized) instruction
    sequence in the target listing, record the target address, map the function to
    its library via the .map; then order libraries by the earliest target address.
    Functions under 5 insns are skipped (they match anywhere -- funcorder's blind spot).
    """
    tgt = norm_lines(f"{OUT}/diff/{module}.tgt.s")
    blt = norm_lines(f"{OUT}/diff/{module}.built.s")
    funcs = map_funcs(f"{OUT}/{module}.map")
    tins = [i for _, i in tgt]
    # built address -> list of (idx range) ; we match each built function body
    bltaddr = [a for a, _ in blt]
    first = {}   # lib -> earliest target addr
    names = sorted(funcs)
    for k, start in enumerate(names):
        name, lib = funcs[start]
        end = names[k + 1] if k + 1 < len(names) else None
        bi = next((j for j, a in enumerate(bltaddr) if a >= start), None)
        if bi is None:
            continue
        body = []
        j = bi
        while j < len(blt) and (end is None or blt[j][0] < end):
            body.append(blt[j][1]); j += 1
        if len(body) < 5:
            continue
        # find body as a contiguous sub-sequence in the target
        for t in range(len(tins) - len(body) + 1):
            if tins[t:t + len(body)] == body:
                ta = tgt[t][0]
                if lib and (lib not in first or ta < first[lib]):
                    first[lib] = ta
                break
    return [lib for lib, _ in sorted(first.items(), key=lambda kv: kv[1])]


def lcs_align(a, b):
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == b[j] else max(dp[i + 1][j], dp[i][j + 1])
    i = j = 0
    rows = []
    while i < n and j < m:
        if a[i] == b[j]:
            rows.append((a[i], b[j])); i += 1; j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            rows.append((a[i], "")); i += 1
        else:
            rows.append(("", b[j])); j += 1
    while i < n:
        rows.append((a[i], "")); i += 1
    while j < m:
        rows.append(("", b[j])); j += 1
    return rows


def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    cmd = sys.argv[1]
    if cmd == "all":
        for mod, order in sorted(all_modules().items()):
            print(f"{mod}: {' '.join(order)}")
    elif cmd == "lst":
        for mod in sys.argv[2:]:
            o = lst_order(mod)
            print(f"{mod}: {' '.join(o) if o else '(no .lst -- run make genmake)'}")
    elif cmd == "target":
        for mod in sys.argv[2:]:
            print(f"{mod} target order: {' '.join(target_order(mod))}")
    elif cmd == "diff":
        for mod in sys.argv[2:]:
            ours = lst_order(mod) or []
            tgt = target_order(mod)
            print(f"=== {mod}: target (left) vs our .lst (right) ===")
            for L, R in lcs_align(tgt, ours):
                mark = "   " if L == R else (" < " if not R else (" > " if not L else " | "))
                print(f"  {L:42}{mark}{R}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
