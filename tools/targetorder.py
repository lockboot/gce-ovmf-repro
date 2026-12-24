#!/usr/bin/env python3
"""Reconstruct the TARGET module's .text function order and compare it to our build.

usage: targetorder.py <target.s> <built.s> <built.map>

For an all-functions-exact DIFF module (same function bodies, different layout), each
of our functions' normalized instruction sequence occurs verbatim in the target. We
find where, read off the target address, and sort our function names by it -> the
target's .text order. Comparing that to our build order (the .lst input-section order)
shows the permutation we must reproduce, and -- using the lib(obj) each function came
from (parsed from the map) -- classifies each divergence by the level that fixes it:

  archive-level  (a whole .lib moved)              -> a build/.lst-order rule
  member-level   (an .obj moved within its .lib)   -> an INF [Sources] edit
  source-level   (a function moved within its .obj) -> a source reorder

Metric: LCS of built-order vs target-order names = functions already in agreement;
100% means our order already matches the target (byte-identity blocked elsewhere).

Produce the inputs with:  make fnmatch MOD=<Module>   (writes diff/<Module>.{tgt,built}.s
and copies <Module>.map into out/clangNN/).
"""
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asmdiff import norm  # noqa: E402

SYM = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+1\s+([A-Za-z_]\w*)$")
SEC = re.compile(r"([A-Za-z0-9_]+)\.lib\(([^)]*)\):\(\.text\.([A-Za-z_]\w*)\)")


def funcs(mapfile):
    out = []
    for line in open(mapfile):
        m = SYM.match(line)
        if m:
            addr, size, name = int(m[1], 16), int(m[2], 16), m[3]
            if size:
                out.append((name, addr, size))
    return out


def origin(mapfile):
    """name -> (libbase, obj) from the map's input-section lines."""
    o = {}
    for line in open(mapfile):
        m = SEC.search(line)
        if m:
            o.setdefault(m[3], (m[1], m[2]))
    return o


def lcs_members(a, b):
    """The set of names kept in a longest common subsequence of two name lists."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i][j] = dp[i - 1][j - 1] + 1 if a[i - 1] == b[j - 1] else max(dp[i - 1][j], dp[i][j - 1])
    keep, i, j = [], n, m
    while i and j:
        if a[i - 1] == b[j - 1]:
            keep.append(a[i - 1]); i -= 1; j -= 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            i -= 1
        else:
            j -= 1
    return set(keep)


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    t, b = norm(sys.argv[1]), norm(sys.argv[2])
    tins = [x for x, _ in t]
    taddr = [a for _, a in t]
    # index each target instruction's position list for fast exact-window search
    pos = {}
    for i, ins in enumerate(tins):
        pos.setdefault(ins, []).append(i)

    fns = funcs(sys.argv[3])
    org = origin(sys.argv[3])

    MIN_INSNS = 5  # functions under ~5 insns are unplaceable (ambiguous bodies)

    def match_starts(body, cap=3):
        """Up to `cap` start indices i with tins[i:i+len]==body (to detect ambiguity)."""
        out = []
        if not body:
            return out
        for i in pos.get(body[0], ()):
            if tins[i:i + len(body)] == body:
                out.append(i)
                if len(out) >= cap:
                    break
        return out

    placed, unplaced, ambiguous, tiny = [], [], [], []
    for name, addr, size in fns:
        if name not in org:
            continue  # data symbol (GUID/PCD/string) -- not a .text function
        body = [x for x, a in b if addr <= int(a, 16) < addr + size]
        if not body or all(x.startswith("int3") for x in body):
            continue
        if len(body) < MIN_INSNS:
            tiny.append(name)       # too short to place reliably (charter caveat)
            continue
        starts = match_starts(body)
        if len(starts) != 1:
            if not starts:
                unplaced.append(name)
            else:
                ambiguous.append(name)  # body occurs >1x in target -- can't pin order
            continue
        placed.append((name, int(taddr[starts[0]], 16), addr))

    built_order = [n for n, _, ba in sorted(placed, key=lambda r: r[2])]
    target_order = [n for n, ta, _ in sorted(placed, key=lambda r: r[1])]

    keep = lcs_members(built_order, target_order)
    agree = len(keep)
    print(f"placed {len(placed)} .text functions uniquely "
          f"(excluded: {len(tiny)} tiny <{MIN_INSNS} insns, {len(ambiguous)} ambiguous/dup-body, "
          f"{len(unplaced)} no-match)")
    print(f"order agreement (LCS): {agree}/{len(placed)} "
          f"= {100*agree/max(1,len(placed)):.1f}%  (100% => our .text order already matches target)")
    moved = [n for n in target_order if n not in keep]
    print(f"\nout-of-place functions ({len(moved)}) in TARGET order, with origin:")
    for n in moved:
        lib, obj = org.get(n, ("?", "?"))
        print(f"    {n:42} <- {lib}({obj})")

    # object-run view: collapse consecutive same-(lib,obj) into runs, both orders
    def runs(order):
        out = []
        for n in order:
            lo = org.get(n, ("?", "?"))
            if not out or out[-1][0] != lo:
                out.append([lo, []])
            out[-1][1].append(n)
        return out

    tr, br = runs(target_order), runs(build_order := built_order)
    print(f"\nTARGET object-run order ({len(tr)} runs)   vs   OUR build ({len(br)} runs):")
    print("  -- TARGET --")
    for (lib, obj), names in tr:
        print(f"    {lib:28} {obj:30} x{len(names)}")
    print("  -- OURS --")
    for (lib, obj), names in br:
        print(f"    {lib:28} {obj:30} x{len(names)}")


if __name__ == "__main__":
    main()
