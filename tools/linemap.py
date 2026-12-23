#!/usr/bin/env python3
"""linemap MOD=<module>: every __LINE__ the image embeds, target vs built, with the first divergence
and the per-file / per-function offset.

Two sources of __LINE__ in a CLANGDWARF build:
  * DebugAssert: lea FileName->rcx; lea Expr->r8; (movl $N,%edx | pushq $N;popq %rdx); call DebugAssert.
    FileName is the embedded __FILE__ string; N is __LINE__. In this build __FILE__ is a bare
    basename with no directory, and two source files can share a basename even inside one object
    (e.g. MpInitLib's AmdSev.c and X64/AmdSev.c), so neither basename nor owning-object keying can
    tell them apart. Asserts are keyed by ENCLOSING FUNCTION instead (built asserts by the built .map
    unit; target asserts by the enclosing fnbound function mapped through its paired built symbol --
    target XIP PEIMs sit at FV offsets, a different coordinate from the .map). Each group is labelled
    <file>:<function>. A drift on a function that is byte-exact in an IDENTICAL/REBASED module is
    tagged REFUTED (same source there, so not real drift; needs out/<snap>/compare.txt).
  * DEBUG("...%a Ln%d...", __func__, __LINE__, ...): lea Fmt->rdx; lea __func__->r8; movl $0x100,%ecx;
    movl $N,%r9d; call DebugPrint. __func__ names the function; N is __LINE__. Grouped by __func__.

For each group the target and built lines are aligned in order; the first line that differs is printed
with its offset (target - built), which is how many source lines Google inserted/removed above it.

Reuses fnbound.collect(). Usage: python3 -I tools/linemap.py <Module>[@GUIDPREFIX]
"""
import bisect
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    s = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


ga = _load("gapaudit")
fb = _load("fnbound")

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{2,}$")


def ripc(ins):
    m = re.search(r"#\s*0x([0-9a-f]+)", ins)
    return int(m[1], 16) if m else None


def imm_edx(ins):
    m = re.match(r"movl?\s+\$0x([0-9a-f]+),\s*%edx$", ins.split("#")[0].strip())
    return int(m[1], 16) if m else None


def imm_r9d(ins):
    m = re.match(r"movl?\s+\$0x([0-9a-f]+),\s*%r9d$", ins.split("#")[0].strip())
    return int(m[1], 16) if m else None


def extract(insns, reader):
    """(asserts {file: [(line,addr)]}, debugs {func: [(line,addr)]}), call-anchored.

    A window of recent instructions is kept; when a `call` is reached it is classified by what the
    window holds (a .c FileName in rcx + a line in edx => DebugAssert; a Ln%d format in rdx + __func__
    in r8 + a line in r9d => DEBUG). Anchoring on the call avoids counting stray immediates."""
    asserts, debugs = {}, {}
    win = []  # recent (reg, kind, value): kind in {'str','edx','r9d','rdx_fmt'}
    for a, mn, ins in insns:
        bare = ins.split("#")[0].strip()
        rt = ripc(ins)
        m = re.match(r"leaq?\s+[^,]+,\s*%(rcx|rdx|r8)$", bare)
        if m and rt is not None:
            s = reader(rt)
            if s:
                win.append((m[1], "str", s))
        pp = re.match(r"pushq?\s+\$0x([0-9a-f]+)$", bare)        # pushq $N ; popq %rdx  (line in rdx)
        if pp:
            win.append(("rdx", "edx", int(pp[1], 16)))
        le = imm_edx(ins)
        if le is not None:
            win.append(("rdx", "edx", le))
        lr = imm_r9d(ins)
        if lr is not None:
            win.append(("r9", "r9d", lr))
        win = win[-10:]
        if mn.startswith("call"):
            regs = {}
            line_edx = line_r9d = fmt_ln = None
            for reg, kind, val in win:
                if kind == "str":
                    regs[reg] = val
                elif kind == "edx":
                    line_edx = val
                elif kind == "r9d":
                    line_r9d = val
            fmt = regs.get("rdx", "")
            fn = regs.get("rcx", "")
            if line_edx is not None and 0 < line_edx < 0x20000 and fn.endswith(".c"):
                asserts.setdefault(fn.replace("\\", "/"), []).append((line_edx, a))
            elif line_r9d is not None and 0 < line_r9d < 0x20000 and "Ln%d" in fmt:
                func = regs.get("r8", "")
                if IDENT.match(func):
                    debugs.setdefault(func, []).append((line_r9d, a))
            win = []
        elif mn.startswith(("ret", "jmp")):
            win = []
    return asserts, debugs


_IDENT_CACHE = None


def identical_index(snap):
    """{(lib, symbol): module} for every function in a module `compare` reports IDENTICAL/REBASED.
    A drift on a function byte-exact in such a module is refuted (same source, so not real drift).
    Needs out/<snap>/compare.txt; returns {} (guard disabled) if absent. Mirrors fnlint's guard."""
    global _IDENT_CACHE
    if _IDENT_CACHE is not None:
        return _IDENT_CACHE
    idx = {}
    snap = snap or ga.SNAP
    cmp_path = os.path.join(ga.ROOT, "out", snap, "compare.txt")
    if not os.path.exists(cmp_path):
        _IDENT_CACHE = idx
        return idx
    lines = [re.match(r"(\S+)\s+(IDENTICAL|REBASED)\b", ln) for ln in open(cmp_path)]
    lines = [m for m in lines if m]
    # Resolve any @GUID prefixes to full GUIDs (as fnbound does) only if needed; target_modules
    # scans the FD, so skip it when no IDENTICAL/REBASED module is a GUID copy.
    tmods = None
    for m in lines:
        base, _, gp = m.group(1).partition("@")
        guid = None
        if gp:
            if tmods is None:
                tmods = ga.target_modules(os.path.join(ga.ROOT, ga.FD))
            cands = [g for n, g, _pe in tmods if n == base and g.startswith(gp.upper())]
            if not cands:
                continue
            guid = cands[0]
        try:
            _efi, mapf = ga.built_paths(base, guid, snap)
            if not mapf or not os.path.exists(mapf):
                continue
            units, _ = ga.map_units(mapf)
        except Exception:
            continue
        for _a, _s, fn, lib, _asm in units:
            idx.setdefault((lib, fn), m.group(1))
    _IDENT_CACHE = idx
    return idx


def group_by_func(asserts, funcof):
    """Regroup {basename: [(line,addr)]} by ENCLOSING FUNCTION (built symbol name), not basename, so
    two source files that share a basename inside one object (e.g. MpInitLib AmdSev.c and
    X64/AmdSev.c) stop merging -- their functions are distinct. Each group records the owning file
    (for display) and lib (for the IDENTICAL guard). funcof(addr) -> (built_symbol, lib)."""
    out = {}
    for base, lst in asserts.items():
        for line, a in lst:
            nm, lib = funcof(a)
            key = nm or f"?@{a:#x}"
            g = out.setdefault(key, {"lines": [], "file": base, "lib": lib})
            g["lines"].append((line, a))
    for g in out.values():
        g["lines"].sort(key=lambda x: x[1])
    return out


def diff_group(tlist, blist):
    """first (t_line, b_line) that differs in order; returns (offset, t_line, b_line) or None if equal."""
    tl = [x[0] for x in tlist]
    bl = [x[0] for x in blist]
    for i in range(min(len(tl), len(bl))):
        if tl[i] != bl[i]:
            return tl[i] - bl[i], tl[i], bl[i]
    if len(tl) != len(bl):
        return None, (tl[len(bl)] if len(tl) > len(bl) else None), (bl[len(tl)] if len(bl) > len(tl) else None)
    return None


def main():
    args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
    pos = [a for a in sys.argv[1:] if "=" not in a]
    mod = args.get("MOD") or (pos[0] if pos else None)
    if not mod:
        sys.exit(__doc__)
    d = fb.collect(mod, args.get("SNAP"), args.get("FD"))
    ta, td = extract(d["tins"], d["treader"])
    ba, bd = extract(d["bins"], d["breader"])
    # Group asserts by ENCLOSING FUNCTION (built symbol), not basename. Built asserts: addr -> built
    # .map unit. Target asserts: XIP PEIMs sit at FV offsets (a different coordinate from the .map),
    # so map addr -> enclosing TARGET fnbound function -> its paired BUILT symbol.
    units = d["units"]
    ustarts = [u[0] for u in units]
    name2lib = {u[2]: u[3] for u in units}

    def funcof_b(addr):
        k = bisect.bisect_right(ustarts, addr) - 1
        if 0 <= k and addr < units[k][0] + units[k][1]:
            return units[k][2], units[k][3]
        return None, None

    trows = sorted(d["rows"], key=lambda r: r[0])
    tstarts = [r[0] for r in trows]

    def funcof_t(addr):
        k = bisect.bisect_right(tstarts, addr) - 1
        if 0 <= k and addr < trows[k][1]:
            nm = trows[k][3]
            return nm, name2lib.get(nm)
        return None, None

    gt, gb = group_by_func(ta, funcof_t), group_by_func(ba, funcof_b)
    ident = identical_index(args.get("SNAP"))

    print(f"# linemap {mod}  (__LINE__ embedded in the image vs our build)")
    print("## ASSERT groups (DebugAssert, keyed by enclosing function / __FILE__):")
    if not ident:
        print("# (IDENTICAL-module drift cross-check disabled: no out/<snap>/compare.txt)")
    keys = sorted(set(gt) | set(gb))
    labels = {k: f"{(gb.get(k) or gt.get(k))['file']}:{k}" for k in keys}
    width = min(max((len(v) for v in labels.values()), default=0), 56)
    for k in keys:
        tg, bg = gt.get(k), gb.get(k)
        tl = tg["lines"] if tg else []
        bl = bg["lines"] if bg else []
        res = diff_group(tl, bl)
        tag = "match" if res is None else (
            f"first divergence: target Ln{res[1]} vs built Ln{res[2]} (offset {res[0]:+d})"
            if res[0] is not None else f"count differs ({len(tl)} target / {len(bl)} built)")
        lib = (bg or tg)["lib"]
        contra = ident.get((lib, k))
        if res is not None and contra:
            tag += f"  [REFUTED by IDENTICAL module {contra}; same function is byte-exact there]"
        print(f"  {labels[k]:{width}} {len(tl):3} t / {len(bl):3} b  {tag}")
    print("## DEBUG '%a Ln%d' groups (by __func__):")
    rows = []
    for fn in sorted(set(td) | set(bd)):
        tl, bl = td.get(fn, []), bd.get(fn, [])
        res = diff_group(tl, bl)
        if res is None:
            continue
        rows.append((fn, tl, bl, res))
    for fn, tl, bl, res in rows:
        if res[0] is not None:
            print(f"  {fn:34} target {[x[0] for x in tl]} / built {[x[0] for x in bl]}  "
                  f"first Ln{res[1]} vs {res[2]} (offset {res[0]:+d})")
        else:
            print(f"  {fn:34} target {[x[0] for x in tl]} / built {[x[0] for x in bl]}  count differs")
    if not rows:
        print("  (all __func__ DEBUG line groups match)")


if __name__ == "__main__":
    main()
