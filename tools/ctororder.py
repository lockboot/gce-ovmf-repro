#!/usr/bin/env python3
"""ctororder MOD...: compare the image's ProcessLibraryConstructorList constructor ORDER to ours.

The constructor call order is BaseTools' Kahn sort over the dependency graph; a difference that is NOT
just a __LINE__ shift is a library constructor-ORDER difference, often fixable by reordering
[LibraryClasses] in a single-consumer library INF we wrote (see notes/slop/autogen-restructure-lane5.md,
the SecurityStubDxe/PvUefiCryptLib case).

Method: our order is read straight from the built DEBUG/AutoGen.c (ground truth). The image order is
recovered by body-matching each target ProcessLibraryConstructorList call target to a named built
constructor (masked disassembly, difflib ratio). Needs `make fnmatch MOD=<mod>` first (writes
<mod>.fn/.tgt.s/.built.s). Read-only; no build.

usage: python3 -I tools/ctororder.py <Module>[@GUID] ...
"""
import difflib
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = glob.glob(os.path.join(ROOT, "out", "*", "diff"))
DIFF = OUT[0] if OUT else os.path.join(ROOT, "out", "diff")
BUILD = os.path.join(ROOT, "edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64")


def parse_s(path):
    B = []
    for l in open(path):
        m = re.match(r"\s*([0-9a-f]+):\s+(.*)", l)
        if m:
            B.append((int(m.group(1), 16), m.group(2)))
    return B


def masked_body(B, start, maxins=60):
    i = next((k for k, (a, _) in enumerate(B) if a == start), None)
    if i is None:
        return []
    out = []
    for a, t in B[i:i + maxins]:
        bare = re.sub(r"\s+", " ", t.split("#")[0].split("<")[0]).strip()
        out.append(re.sub(r"0x[0-9a-f]+", "H", bare))
        if bare.split(" ")[0].startswith("ret"):
            break
    return out


def ctor_calls(B, start, ninsn):
    """call targets in the ctor body, in order, de-duplicated of assert helpers (targets seen >2x)."""
    i = next((k for k, (a, _) in enumerate(B) if a == start), None)
    if i is None:
        return []
    seq = []
    from collections import Counter
    cnt = Counter()
    for a, t in B[i:i + ninsn]:
        bare = t.split("#")[0].split("<")[0].strip()
        m = re.match(r"callq\s+0x([0-9a-f]+)", t)
        if m:
            tgt = int(m.group(1), 16)
            seq.append(tgt)
            cnt[tgt] += 1
        if bare.split(" ")[0] == "retq":   # stop at the function's end
            break
    helpers = {k for k, v in cnt.items() if v >= 3}
    seen, out = set(), []
    for t in seq:
        if t in helpers or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def built_ctor_order(mod):
    base = mod.split("@")[0]
    ag = glob.glob(f"{BUILD}/**/{base}/DEBUG/AutoGen.c", recursive=True)
    if not ag:
        return None
    body = open(ag[0]).read()
    m = re.search(r"ProcessLibraryConstructorList \(.*?\{(.*?)\n\}", body, re.S)
    if not m:
        return []
    return re.findall(r"Status = (\w+)", m.group(1))


def analyze(mod):
    base = mod.split("@")[0]
    fn = os.path.join(DIFF, f"{mod}.fn")
    if not os.path.exists(fn):
        fn = os.path.join(DIFF, f"{base}.fn")
    if not os.path.exists(fn):
        return f"{mod}: no .fn (run make fnmatch MOD={mod})"
    txt = open(fn).read()
    m = re.search(r"(EXACT|[\d.]+)\s+ProcessLibraryConstructorList(?:\s+\((\d+) insns, target ~0x([0-9a-f]+)\))?", txt)
    if not m:
        return f"{mod}: no ProcessLibraryConstructorList"
    if m.group(1) == "EXACT":
        return f"{mod}: ctor EXACT (order matches)"
    n, tgt = int(m.group(2)), int(m.group(3), 16)
    names = built_ctor_order(mod)
    tag = os.path.join(DIFF, f"{mod}.tgt.s")
    bg = os.path.join(DIFF, f"{mod}.built.s")
    if not (os.path.exists(tag) and os.path.exists(bg) and names):
        return f"{mod}: ctor {m.group(1)} but missing .s/AutoGen for body-match"
    Bt, Bb = parse_s(tag), parse_s(bg)
    # built ctor start: first call-dense function whose call count == len(names); locate by the first
    # AutoGen assert line immediate is unreliable across modules -> use the .fn built addr if present.
    bm = re.search(rf"ProcessLibraryConstructorList.*?built ~0x([0-9a-f]+)", txt)
    tcalls = ctor_calls(Bt, tgt, n * 4)
    # built order from AutoGen names; map target calls to names by body
    # build name->built body via built ctor call targets
    # find built ctor start by scanning for a function whose ctor_calls length matches len(names)
    bstart = None
    if bm:
        bstart = int(bm.group(1), 16)
    else:
        # heuristic: scan built functions for one with len(names) unique non-helper calls near tgt size
        for a, t in Bb:
            if t.startswith("pushq") :
                cc = ctor_calls(Bb, a, n * 4)
                if len(cc) == len(names):
                    bstart = a
                    break
    bcalls = ctor_calls(Bb, bstart, n * 4) if bstart else []
    if len(bcalls) != len(names):
        return f"{mod}: ctor {m.group(1)}; built-call/name mismatch ({len(bcalls)} vs {len(names)}) -- inspect manually"
    name_of_body = {}
    for addr, nm in zip(bcalls, names):
        name_of_body[nm] = masked_body(Bb, addr)
    image = []
    for ta in tcalls:
        tb = masked_body(Bt, ta)
        best = max(names, key=lambda nm: difflib.SequenceMatcher(a=tb, b=name_of_body[nm]).ratio())
        r = difflib.SequenceMatcher(a=tb, b=name_of_body[best]).ratio()
        image.append(best if r > 0.6 else f"?{ta:#x}")
    short = lambda L: [x.replace("Constructor", "").replace("Lib", "")[:12] for x in L]
    if short(image) == short(names):
        return f"{mod}: ctor {m.group(1)} but ORDER matches -> __LINE__/codegen, not order"
    return (f"{mod}: ctor {m.group(1)} ORDER DIFFERS\n    OURS : {short(names)}\n    IMAGE: {short(image)}")


def main():
    mods = [a for a in sys.argv[1:] if not a.startswith("-")]
    for mod in mods:
        print(analyze(mod))


if __name__ == "__main__":
    main()
