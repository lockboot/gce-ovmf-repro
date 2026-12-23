#!/usr/bin/env python3
"""Decode a module's ProcessLibraryConstructorList: the call-sequence of library constructors that
BaseTools emits in its sorted library order. The image's sequence is a direct readout of Google's
library order and (constructor-bearing) composition. We name the image's call targets by byte-matching
each callee against our build, then diff the image sequence vs ours.

usage: python3 -I tools/ctorlist.py <Module>[@GUID]
Read-only. Reuses fnbound.collect + gapaudit.mask.
"""
import importlib.util, os, re, sys, bisect

HERE = os.path.dirname(os.path.abspath(__file__))
def _load(n):
    s = importlib.util.spec_from_file_location(n, os.path.join(HERE, n + ".py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
ga = _load("gapaudit"); fb = _load("fnbound")

CALL = re.compile(r"call\w*\s+0x([0-9a-f]+)")


def body_to_ret(insns, start, limit=4000):
    """masked insns + call-target addrs for the function at `start`, up to its first ret/tail-jmp."""
    out, calls, seen = [], [], False
    for a, mn, i in insns:
        if a < start:
            continue
        seen = True
        out.append(ga.mask(i))
        m = CALL.search(i.split("#")[0])
        if m:
            calls.append((a, int(m.group(1), 16)))
        if mn.startswith("ret"):
            break
        if len(out) > limit:
            break
    return out, calls


def main():
    mod = sys.argv[1]
    d = fb.collect(mod, None, None)
    tins = d["tins"]; bins = d["bins"]
    b_addr2name = {v[0]: k for k, v in d["bfuncs"].items()}
    # index our build's functions by masked body (exact) and by first-8 masked insns (fallback)
    full_idx, head_idx = {}, {}
    for name, (ba, bsz, lib, bev, bbody) in d["bfuncs"].items():
        mm = tuple(ga.mask(i) for _a, _mn, i in bbody)
        full_idx.setdefault(mm, name)
        if len(mm) >= 3:
            head_idx.setdefault(mm[:8], name)

    def name_target(addr):
        mm, _ = body_to_ret(tins, addr)
        mm = tuple(mm)
        if mm in full_idx:
            return full_idx[mm]
        if mm[:8] in head_idx:
            return head_idx[mm[:8]] + "?"
        # longest masked_run against each bfunc head as a last resort is costly; just mark unknown
        return f"<unknown@{addr:#x}>"

    # our built ProcessLibraryConstructorList
    bf = d["bfuncs"].get("ProcessLibraryConstructorList")
    if not bf:
        print(f"{mod}: no built ProcessLibraryConstructorList"); return
    ba = bf[0]
    _bm, bcalls = body_to_ret(bins, ba)
    ours = [b_addr2name.get(t, f"<?{t:#x}>") for _a, t in bcalls]

    # image ProcessLibraryConstructorList: prefer fnbound's anchored row range; fall back to the .fn est.
    tstart = tend = None
    for s, e, nm, paired, conf, ev, idc in d["rows"]:
        if paired == "ProcessLibraryConstructorList":
            tstart, tend = s, e; break
    if tstart is None:
        fnf = os.path.join(ga.ROOT, "out", ga.SNAP, "diff", mod + ".fn")
        if os.path.exists(fnf):
            for ln in open(fnf):
                m = re.search(r"ProcessLibraryConstructorList.*target ~0x([0-9a-f]+)", ln)
                if m:
                    tstart = int(m.group(1), 16); break
    if tstart is None:
        print(f"{mod}: no target ctor-list range"); return
    tcalls = [(a, t) for a, t in body_to_ret(tins, tstart)[1] if tend is None or a < tend]
    image = [name_target(t) for _a, t in tcalls]

    # Drop the per-entry ASSERT_EFI_ERROR / DEBUG machinery; keep the actual constructor calls.
    def ctors_only(seq):
        return [x for x in seq if not x.lstrip("<").startswith(("Debug", "CpuDeadLoop", "CpuBreakpoint"))]
    image, ours = ctors_only(image), ctors_only(ours)

    # Normalise head-only matches ("Name?") to the full name for comparison.
    norm = lambda s: [x.rstrip("?") for x in s]
    image, ours = norm(image), norm(ours)
    print(f"# ctorlist {mod}: image {len(image)} ctors / ours {len(ours)}")
    print(f"## image sequence:\n  " + " ".join(image))
    print(f"## our sequence:\n  " + " ".join(ours))
    si, so = set(image), set(ours)
    print("## image-only (calls image makes, we don't): " + ", ".join(sorted(si - so)) or " none")
    print("## our-only (calls we make, image doesn't): " + ", ".join(sorted(so - si)) or " none")
    # order diff among the common set
    ci = [x for x in image if x in so]; co = [x for x in ours if x in si]
    print("## order differs among common: " + ("YES" if ci != co else "no"))


if __name__ == "__main__":
    main()
