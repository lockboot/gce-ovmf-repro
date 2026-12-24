#!/usr/bin/env python3
"""Per-function comparison of a built module against the target, using the built linker map.

usage: fnmatch.py <target.s> <built.s> <built.map> [Function...]

For each function in the built map (.text symbols), takes its normalized instructions and finds
the best-matching window in the target listing. Prints EXACT when an identical instruction
sequence (addresses normalized) exists in the target, otherwise the best similarity ratio and
the target address of the best window. Use it to tell compiler differences (unpatched upstream
functions that never match) from source differences (single functions that do not match).
"""
import difflib
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from asmdiff import norm  # noqa: E402

SYM = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+1\s+([A-Za-z_]\w*)$")


INSEC = re.compile(r":\((\.[\w.$]+)\)\s*$")


def funcs(mapfile):
    """Sized symbols from code input sections only. The .text output section also holds merged
    .rodata/.data input sections (PCDs, GUIDs, tables); those are not functions."""
    out = []
    sec = ".text"
    for line in open(mapfile):
        s = INSEC.search(line)
        if s:
            sec = s[1]
            continue
        m = SYM.match(line)
        if m:
            addr, size, name = int(m[1], 16), int(m[2], 16), m[3]
            if size and sec.startswith(".text"):
                out.append((name, addr, size))
    return out


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    t, b = norm(sys.argv[1]), norm(sys.argv[2])
    want = set(sys.argv[4:])
    tins = [x for x, _ in t]
    tjoined = "\n".join(tins)
    exact = total = 0
    for name, addr, size in funcs(sys.argv[3]):
        if want and name not in want:
            continue
        body = [x for x, a in b if addr <= int(a, 16) < addr + size]
        if not body or all(x.startswith("int3") for x in body):
            continue  # data or padding
        total += 1
        if "\n".join(body) in tjoined:
            exact += 1
            print(f"EXACT   {name}")
            continue
        best, where = 0.0, None
        n = len(body)
        for i in range(0, max(1, len(tins) - n // 2)):
            if tins[i] != body[0] and i and tins[i - 1] != "retq":
                continue
            r = difflib.SequenceMatcher(None, tins[i:i + n + n // 4], body, autojunk=False).ratio()
            if r > best:
                best, where = r, t[i][1]
        print(f"{best:5.3f}   {name:40} ({n} insns, target ~0x{where})")
    print(f"# {exact}/{total} functions exact")


if __name__ == "__main__":
    main()
