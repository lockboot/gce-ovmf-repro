#!/usr/bin/env python3
"""formscan.py: scan non-exact functions for two recurring source-form patterns by INSTRUCTION
FORM, so they can be fixed without reading each function by hand.

  Pattern 1  ASSERT form.  Our ASSERT_EFI_ERROR (Status) emits a DEBUG print of the format string
             "\\nASSERT_EFI_ERROR (Status = %r)\\n" (DebugPrint triple, ~11 insns) before the
             DebugAssert; the image's plain ASSERT (!EFI_ERROR (Status)) emits the DebugAssert only.
             We read the format string through fnbound's string reader on BOTH sides and attribute
             each reference to its enclosing function, then flag a function where our count differs
             from the image's (ours > image = switch ASSERT_EFI_ERROR -> ASSERT (!EFI_ERROR ());
             image > ours = the reverse).  This is the U66-rev-3 lever (commit 0f4f394480).

  Pattern 2  Status polarity.  `== / != EFI_SUCCESS` tests the whole value (ZF: je/jne, sete/setne);
             `EFI_ERROR (Status)` tests the sign bit (SF: js/jns, sets/setns).  In a differing run
             where one side uses a ZF conditional and the other an SF conditional we flag it; our
             code can be switched to match (a polarity change is BEHAVIOUR -- describe it plainly).

Pairing and the differing runs come from verify-lead (fnbound bounds + the masked-run anchor), so the
scanner adds no new pairing logic.  A function flagged here is a CANDIDATE: confirm each fix with a
full build + `make metrics` and an exact-set check, in order of how many modules it touches (printed).

Usage:
  python3 -I tools/formscan.py [Module[@GUID8] ...]      # default: all DIFF modules in compare.txt
  python3 -I tools/formscan.py --pattern 1|2 [Module...] # only one pattern
"""
import bisect
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


vl = _load("verify-lead")
ga = vl.ga
fb = vl.fb

AEE = "ASSERT_EFI_ERROR (Status"          # the ASSERT_EFI_ERROR DEBUG format string (substring)
ZF = {"je", "jne", "sete", "setne", "cmove", "cmovne", "jz", "jnz"}   # == / != test (zero flag)
SF = {"js", "jns", "sets", "setns", "cmovs", "cmovns"}                # EFI_ERROR sign-bit test
_RIPC = re.compile(r"#\s*0x([0-9a-f]+)")
_EDX = re.compile(r"movl?\s+\$0x([0-9a-f]+),\s*%edx$")
_MNEM = re.compile(r"^([a-z][a-z0-9]*)")


def ripc(text):
    m = _RIPC.search(text)
    return int(m[1], 16) if m else None


def diff_modules(cmp_txt):
    out = []
    for line in open(cmp_txt):
        p = line.split()
        if len(p) >= 2 and p[1] == "DIFF":
            out.append(p[0])
    return out


def funcof(starts, ends, names):
    """addr -> enclosing function name, via a sorted start table."""
    def f(addr):
        k = bisect.bisect_right(starts, addr) - 1
        if 0 <= k and addr < ends[k]:
            return names[k]
        return None
    return f


def assert_line_after(insns, idx):
    """The DebugAssert __LINE__ (movl $N,%edx) within the next ~12 instructions after idx, else None."""
    for a, mn, text in insns[idx + 1:idx + 13]:
        m = _EDX.match(text.split("#")[0].strip())
        if m:
            return int(m[1], 16)
        if mn.startswith(("ret", "jmp")):
            break
    return None


def aee_sites(insns, reader, fof):
    """{function: [__LINE__ or addr]} for every ASSERT_EFI_ERROR format-string reference."""
    out = {}
    for i, (a, mn, text) in enumerate(insns):
        rt = ripc(text)
        if rt is None:
            continue
        s = reader(rt)
        if not s or AEE not in s:
            continue
        fn = fof(a)
        if fn is None:
            continue
        ln = assert_line_after(insns, i)
        out.setdefault(fn, []).append(ln if ln is not None else a)
    return out


def mnem(n1_text):
    m = _MNEM.match(n1_text)
    return m[1] if m else ""


def polarity_flags(nontrivial):
    """Replace runs where one side uses a ZF conditional and the other an SF conditional."""
    flags = []
    for tag, ti, bi in nontrivial:
        tset = {mnem(x) for x in ti}
        bset = {mnem(x) for x in bi}
        t_zf, t_sf = tset & ZF, tset & SF
        b_zf, b_sf = bset & ZF, bset & SF
        # image sign-test, ours zero-test (ours == EFI_SUCCESS, image EFI_ERROR) or the reverse
        if (t_sf and b_zf and not t_zf) or (t_zf and b_sf and not b_zf):
            flags.append((sorted(t_zf | t_sf), sorted(b_zf | b_sf), ti, bi))
    return flags


def scan_module(mod, patterns):
    info = vl.context(mod)
    units = info["units"]                      # (addr,size,name,lib,asm)
    bstarts = sorted(u[0] for u in units)
    byaddr = {u[0]: u for u in units}
    bnames = [byaddr[s][2] for s in bstarts]
    bends = [byaddr[s][0] + byaddr[s][1] for s in bstarts]
    fof_b = funcof(bstarts, bends, bnames)
    rows = sorted(info["rows"], key=lambda r: r[0])   # (s,e,?,name,conf,...)
    tstarts = [r[0] for r in rows]
    tends = [r[1] for r in rows]
    tnames = [r[3] for r in rows]
    fof_t = funcof(tstarts, tends, tnames)

    aee_b = aee_sites(info["bins"], info["breader"], fof_b) if 1 in patterns else {}
    aee_t = aee_sites(info["tins"], info["treader"], fof_t) if 1 in patterns else {}

    tjoin = info["tjoin1"]
    results = []                                # (fn, pattern, detail)
    for addr, size, fn, lib, asm in sorted(units, key=lambda u: u[0]):
        body = info["bfuncs"][fn][4]
        if not body:
            continue
        if "\n".join(vl.n1(x[2]) for x in body) in tjoin:
            continue                            # exact, skip
        # Pattern 1
        if 1 in patterns:
            nb, nt = len(aee_b.get(fn, [])), len(aee_t.get(fn, []))
            if nb != nt:
                which = "ours ASSERT_EFI_ERROR, image plain ASSERT" if nb > nt \
                    else "image ASSERT_EFI_ERROR, ours plain ASSERT"
                results.append((fn, 1, {"ours": nb, "image": nt, "which": which,
                                        "lines": sorted(x for x in aee_b.get(fn, []) if x and x < 0x20000)}))
        # Pattern 2 -- needs the differing runs from verify-lead
        if 2 in patterns:
            r = vl.verify(info, fn)
            if r["verdict"] in ("PRESENT-AND-EXACT", "MIS-PAIRED"):
                continue
            pol = polarity_flags(r.get("nontrivial") or [])
            for tcond, bcond, ti, bi in pol:
                results.append((fn, 2, {"image_cond": tcond, "ours_cond": bcond,
                                        "ti": ti[:4], "bi": bi[:4]}))
    return results


def main():
    argv = sys.argv[1:]
    patterns = {1, 2}
    if "--pattern" in argv:
        i = argv.index("--pattern")
        patterns = {int(argv[i + 1])}
        del argv[i:i + 2]
    mods = [a for a in argv if not a.startswith("--")]
    if not mods:
        cmp_txt = os.path.join(ga.ROOT, "out", ga.SNAP, "compare.txt")
        mods = diff_modules(cmp_txt)

    all_hits = []                               # (mod, fn, pattern, detail)
    for mod in mods:
        try:
            for fn, pat, detail in scan_module(mod, patterns):
                all_hits.append((mod, fn, pat, detail))
        except Exception as exc:
            print(f"# {mod}: ERROR {exc}", file=sys.stderr)

    # module-impact ranking: how many distinct modules each flagged function name touches
    mods_by_fn = {}
    for mod, fn, pat, _d in all_hits:
        mods_by_fn.setdefault(fn, set()).add(mod)

    for pat in sorted(patterns):
        hits = [h for h in all_hits if h[2] == pat]
        title = "Pattern 1  ASSERT_EFI_ERROR vs plain ASSERT" if pat == 1 \
            else "Pattern 2  status polarity (== EFI_SUCCESS / ZF  vs  EFI_ERROR / SF)"
        print(f"\n=== {title} ===")
        if not hits:
            print("  (no sites flagged)")
            continue
        hits.sort(key=lambda h: (-len(mods_by_fn[h[1]]), h[1], h[0]))
        for mod, fn, _pat, d in hits:
            impact = len(mods_by_fn[fn])
            if pat == 1:
                site = ("Ln " + ",".join(str(x) for x in d["lines"])) if d["lines"] else "(addr-only)"
                print(f"  [{impact}mod] {mod:26} {fn:38} ours={d['ours']} image={d['image']}  "
                      f"{d['which']}  {site}")
            else:
                print(f"  [{impact}mod] {mod:26} {fn:38} image={d['image_cond']} ours={d['ours_cond']}")
                for x in d["ti"]:
                    print(f"            T: {x}")
                for x in d["bi"]:
                    print(f"            B: {x}")
    print(f"\n# scanned {len(mods)} modules; "
          f"{sum(1 for h in all_hits if h[2] == 1)} Pattern-1 hits, "
          f"{sum(1 for h in all_hits if h[2] == 2)} Pattern-2 hits")


if __name__ == "__main__":
    main()
