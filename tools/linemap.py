#!/usr/bin/env python3
"""linemap MOD=<module>: every __LINE__ the image embeds, target vs built, with the first divergence
and the per-file / per-function offset.

Two sources of __LINE__ in a CLANGDWARF build:
  * DebugAssert: lea FileName->rcx; lea Expr->r8; (movl $N,%edx | pushq $N;popq %rdx); call DebugAssert.
    FileName is the embedded __FILE__ string; N is __LINE__. In this build __FILE__ is a bare
    basename with no directory, so two source files sharing a basename (e.g. PlatformPei/IntelTdx.c
    and library PlatformInitLib/IntelTdx.c) used to merge under 'IntelTdx.c' and misalign. Groups are
    keyed by owning object / basename instead: built asserts by the built .map address window, target
    asserts by their enclosing fnbound function mapped through its paired built function to that
    function's lib (target XIP PEIMs sit at FV offsets, a different coordinate from the .map). An
    unpaired/out-of-range address falls back to '?/<file>'.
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


def filelabel(key):
    """Readable display of a __FILE__ group key: drop the long bind-mount workspace prefix so a full
    path shows as e.g. OvmfPkg/Library/PlatformInitLib/IntelTdx.c. Trimming only the shared prefix
    keeps every label unique (the part after the marker is what distinguishes the files)."""
    marker = "edk2_files_dir/"
    i = key.rfind(marker)
    return key[i + len(marker):] if i >= 0 else key


def owner_fn(units):
    """addr -> owning object (lib short name, no '.lib') from the built .map units; None outside any
    unit. The embedded DebugAssert __FILE__ in this build is a bare basename (no directory), so the
    .map owning object is the only thing that tells two same-basename source files apart."""
    starts = [u[0] for u in units]

    def owner(addr):
        k = bisect.bisect_right(starts, addr) - 1
        if 0 <= k and addr < units[k][0] + units[k][1]:
            lib = units[k][3] or ""
            return lib[:-4] if lib.endswith(".lib") else (lib or "?")
        return None

    return owner


def split_by_owner(groups, owner):
    """Regroup {file: [(line,addr)]} into {owningobj/file: [...]} so two source files sharing a
    basename (e.g. PlatformPei/IntelTdx.c vs library PlatformInitLib/IntelTdx.c, both embedding the
    bare string 'IntelTdx.c') stop merging. Built-map address windows classify both target and built
    asserts -- byte-repro keeps the two layouts aligned where it matters; an address outside every
    unit falls back to '?/<file>'. Lines within a group are re-sorted by address."""
    out = {}
    for f, lst in groups.items():
        base = f.rsplit("/", 1)[-1]
        for line, a in lst:
            lib = owner(a)
            out.setdefault(f"{lib}/{base}" if lib else f"?/{base}", []).append((line, a))
    for lst in out.values():
        lst.sort(key=lambda x: x[1])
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
    # Built asserts: classify by built-map address window. Target asserts: XIP PEIMs sit at FV
    # offsets, a different coordinate from the built .map, so classify by the enclosing TARGET
    # function (fnbound boundaries) mapped through its paired BUILT function to that function's lib.
    owner_b = owner_fn(d["units"])
    name2lib = {u[2]: (u[3][:-4] if u[3].endswith(".lib") else (u[3] or "?")) for u in d["units"]}
    trows = sorted(d["rows"], key=lambda r: r[0])
    tstarts = [r[0] for r in trows]

    def owner_t(addr):
        k = bisect.bisect_right(tstarts, addr) - 1
        if 0 <= k and addr < trows[k][1]:
            return name2lib.get(trows[k][3])
        return None

    ta, ba = split_by_owner(ta, owner_t), split_by_owner(ba, owner_b)

    print(f"# linemap {mod}  (__LINE__ embedded in the image vs our build)")
    print("## ASSERT groups (DebugAssert, keyed by owning object / __FILE__):")
    keys = sorted(set(ta) | set(ba))
    labels = {k: filelabel(k) for k in keys}
    width = min(max((len(v) for v in labels.values()), default=0), 60)
    for f in keys:
        tl, bl = ta.get(f, []), ba.get(f, [])
        res = diff_group(tl, bl)
        tag = "match" if res is None else (
            f"first divergence: target Ln{res[1]} vs built Ln{res[2]} (offset {res[0]:+d})"
            if res[0] is not None else f"count differs ({len(tl)} target / {len(bl)} built)")
        print(f"  {labels[f]:{width}} {len(tl):3} target / {len(bl):3} built asserts  {tag}")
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
