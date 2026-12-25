#!/usr/bin/env python3
"""Byte-, function-, and layout-level progress metrics for modules that are not yet byte-identical.

usage: metrics.py <target.fd> <outdir> <compare.txt> [--tip SHA] [--write]

For every DIFF module in <compare.txt> (output of tools/compare.py, including the per-FILE_GUID
<Name>@<GUID8> copies) it disassembles the target copy and our build with llvm-objdump (one Docker
run for all modules), reads the build's linker map, and collects:
  - differing bytes (ndiff from compare.txt) and the two module sizes;
  - functions exact / total (funcmatch semantics: a normalized body that occurs ANYWHERE in the
    target, call/jmp and rip displacements masked -- blind to WHERE it lands);
  - in place: exact AND starting at the same offset from .text start as in the target (strict
    positional count; position also pins tiny/ambiguous bodies);
  - order: LCS order-agreement of the placed functions (built .text order vs target .text order),
    plus the first movers (name and lib/obj they came from);
  - first divergence per PE section (.text/.data/.rdata/...): the first offset where target and
    built bytes differ and the map symbol it falls in -- where layout first goes wrong even when
    every function body is exact.
Prints a per-module table and totals. With --write it also
  - appends one row to notes/metrics.csv (history over time; new fields appended, old rows empty),
  - rewrites notes/metrics.md (per-module table with the change since the previous run),
  - updates the <!-- metrics:begin/end --> block in README.md (one-line totals with deltas).
"""
import csv
import datetime
import glob
import importlib.util
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IMAGE = os.environ.get("IMAGE", "goog-edk2:build")
X64 = os.path.join(ROOT, "edk2", "Build", "OvmfX64", "DEBUG_CLANGDWARF", "X64")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compare = _load("compare")
asmdiff = _load("asmdiff")
funcmatch = _load("funcmatch")
targetorder = _load("targetorder")
norm = asmdiff.norm

# A bare symbol line in the lld map: "<vma> <lma> <size> <align>   Name" (Name = identifier only).
MAPSYM = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+([A-Za-z_]\w*)\s*$")


def diff_modules(compare_txt):
    """{module key: (target size, built size, ndiff)} for DIFF lines."""
    out = {}
    for line in open(compare_txt):
        p = line.split()
        if len(p) >= 2 and p[1] == "DIFF":
            kv = dict(x.split("=", 1) for x in p[2:] if "=" in x)
            out[p[0]] = (int(kv["target"]), int(kv["built"]), int(kv["ndiff"]))
    return out


def map_for(outdir, key):
    """The linker map of our build of <key>. A duplicated module's copies build in
    <Name>/<FILE_GUID>/ (overridden GUID) or <Name>/<Name>/ (the INF's own FILE_GUID)."""
    name, _, g8 = key.partition("@")
    if not g8:
        p = os.path.join(outdir, name + ".map")
        return p if os.path.exists(p) else None
    default = None
    for d in glob.glob(os.path.join(X64, "**", name, "*", "OUTPUT", name + ".map"), recursive=True):
        sub = os.path.basename(os.path.dirname(os.path.dirname(d)))
        if sub.upper().startswith(g8):
            return d
        if sub == name:
            default = d
    return default


def map_symbols(mapfile):
    """Sorted [(vma, size, name)] of every sized bare symbol (all sections), for RVA lookup."""
    out = []
    for line in open(mapfile):
        m = MAPSYM.match(line)
        if m:
            vma, size = int(m[1], 16), int(m[2], 16)
            if size:
                out.append((vma, size, m[3]))
    out.sort()
    return out


def sym_at(syms, rva):
    """Name of the sized symbol covering rva, or None (padding/gap between symbols)."""
    import bisect
    i = bisect.bisect_right(syms, (rva, float("inf"))) - 1
    if 0 <= i < len(syms):
        vma, size, name = syms[i]
        if vma <= rva < vma + size:
            return name
    return None


def pe_sections_va(pe):
    """[(name, va, raw_off, raw_size)] for a PE32+/TE image; [] if unparseable."""
    if pe[:2] == b"MZ":
        e = struct.unpack_from("<I", pe, 0x3C)[0]
        nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
        off = e + 24 + optsz
    elif pe[:2] == b"VZ":
        nsec, off = pe[4], 40
    else:
        return []
    out = []
    for i in range(nsec):
        name, _vs, va, rs, ro = struct.unpack_from("<8sIIII", pe, off + 40 * i)
        out.append((name.rstrip(b"\0").decode(errors="replace"), va, ro, rs))
    return out


def section_divergence(tgt_pe, built_pe, syms):
    """[(section, rva, symbol)] of the first differing byte in each PE section (built layout)."""
    res = []
    n = min(len(tgt_pe), len(built_pe))
    for name, va, ro, rs in pe_sections_va(built_pe):
        end = min(ro + rs, n)
        first = next((fo for fo in range(ro, end) if tgt_pe[fo] != built_pe[fo]), None)
        if first is None and ro < n <= ro + rs and len(tgt_pe) != len(built_pe):
            first = n  # sections match up to the shorter image, which ends inside this section
        if first is not None:
            rva = va + (first - ro)
            res.append((name, rva, sym_at(syms, rva) or "?"))
    return res


def analyze(tgt_s, built_s, mapfile, tgt_pe, built_pe):
    """Per-module function and layout metrics. Returns a dict (see keys below)."""
    t, b = norm(tgt_s), norm(built_s)
    tins = [x for x, _ in t]
    taddr = [int(a, 16) for _, a in t]
    tjoined = "\n".join(tins)
    pos = {}
    for i, ins in enumerate(tins):
        pos.setdefault(ins, []).append(i)
    # instruction address -> index of the next instruction at-or-after it, to slice bodies by addr
    bidx = {int(a, 16): i for i, (_, a) in enumerate(b)}

    tfuncs = funcmatch.funcs(mapfile)              # (name, addr, size) .text code symbols
    org = targetorder.origin(mapfile)              # name -> (lib, obj)
    tbase = taddr[0] if taddr else 0
    bbase = min((a for _, a, _ in tfuncs), default=0)

    exact = total = inplace = 0
    placed = []        # (name, target_off, built_off) uniquely locatable in the target
    for name, addr, size in tfuncs:
        body = [x for x, a in b if addr <= int(a, 16) < addr + size]
        if not body or all(x.startswith("int3") for x in body):
            continue                                # data / padding, not a function
        total += 1
        if "\n".join(body) not in tjoined:
            continue
        exact += 1
        n = len(body)
        starts = [i for i in pos.get(body[0], ()) if tins[i:i + n] == body]
        boff = addr - bbase
        toffs = {taddr[i] - tbase: taddr[i] for i in starts}
        if boff in toffs:                           # body present at the SAME .text offset
            inplace += 1
            placed.append((name, boff, boff))       # position pins it (tiny/ambiguous too)
        elif len(starts) == 1:                      # unique elsewhere -> a mover
            placed.append((name, taddr[starts[0]] - tbase, boff))
        # else ambiguous (body occurs >1x, none at boff) -> not placeable for order

    built_order = [p[0] for p in sorted(placed, key=lambda r: r[2])]
    target_order = [p[0] for p in sorted(placed, key=lambda r: r[1])]
    keep = targetorder.lcs_members(built_order, target_order)
    movers = [(n, org.get(n, ("?", "?"))) for n in target_order if n not in keep]

    syms = map_symbols(mapfile)
    secdiv = section_divergence(tgt_pe, built_pe, syms)
    return {"exact": exact, "total": total, "inplace": inplace,
            "placed": len(placed), "agree": len(keep), "movers": movers, "secdiv": secdiv}


def fmt_movers(movers, k=3):
    if not movers:
        return "-"
    out = [f"{n} ({lib}/{obj})" for n, (lib, obj) in movers[:k]]
    if len(movers) > k:
        out.append(f"+{len(movers) - k} more")
    return "; ".join(out)


def fmt_secdiv(secdiv):
    if not secdiv:
        return "-"
    return "; ".join(f"{s}@0x{rva:x} ({sym})" for s, rva, sym in secdiv)


def main():
    argv = sys.argv[1:]
    tip = ""
    if "--tip" in argv:
        i = argv.index("--tip")
        tip = argv[i + 1]
        del argv[i:i + 2]
    write = "--write" in argv
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 3:
        sys.exit(__doc__)
    fd, outdir, cmp_txt = args
    mods = diff_modules(cmp_txt)

    work = os.path.join(outdir, "metrics")
    os.makedirs(os.path.join(work, "tgt"), exist_ok=True)
    names = {}
    for g, n, _pe in compare.mods_with_guid(fd):
        names.setdefault(n, []).append(g)
    tgt_pe = {}
    for g, n, pe in compare.mods_with_guid(fd):
        key = n if len(names[n]) == 1 else f"{n}@{g[:8]}"
        if key in mods:
            open(os.path.join(work, "tgt", key + ".efi"), "wb").write(pe)
            tgt_pe[key] = pe
    built = {}
    for key in mods:
        name, _, g8 = key.partition("@")
        if g8:
            g = next(x for x in names[name] if x.startswith(g8))
            built[key] = compare.built_path(outdir, name, g)
        else:
            built[key] = os.path.join(outdir, name + ".efi")

    # One container for all disassembly.
    script = []
    for key in mods:
        script.append(f"llvm-objdump -d --no-show-raw-insn '/o/metrics/tgt/{key}.efi' > '/o/metrics/{key}.tgt.s'")
        rel = os.path.relpath(built[key], outdir)
        script.append(f"llvm-objdump -d --no-show-raw-insn '/o/{rel}' > '/o/metrics/{key}.built.s'")
    subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-v",
                    f"{os.path.abspath(outdir)}:/o", IMAGE, "bash", "-c", " && ".join(script)], check=True)

    rows = []
    for key in sorted(mods):
        tsz, bsz, nd = mods[key]
        m = map_for(outdir, key)
        a = None
        if m and built[key] and os.path.exists(built[key]):
            a = analyze(os.path.join(work, key + ".tgt.s"), os.path.join(work, key + ".built.s"),
                        m, tgt_pe[key], open(built[key], "rb").read())
        rows.append((key, tsz, bsz, nd, a))

    tb = sum(r[3] for r in rows)
    fx = sum(r[4]["exact"] for r in rows if r[4])
    ft = sum(r[4]["total"] for r in rows if r[4])
    ip = sum(r[4]["inplace"] for r in rows if r[4])
    agree = sum(r[4]["agree"] for r in rows if r[4])
    placed = sum(r[4]["placed"] for r in rows if r[4])

    print(f"{'module':28} {'target':>8} {'built':>8} {'ndiff':>8}  {'exact':>9} {'in place':>9} {'order':>6}")
    for key, tsz, bsz, nd, a in rows:
        if a:
            fn = f"{a['exact']}/{a['total']}"
            ipc = f"{a['inplace']}/{a['total']}"
            od = f"{100 * a['agree'] / a['placed']:.0f}%" if a["placed"] else "n/a"
        else:
            fn = ipc = od = "n/a"
        print(f"{key:28} {tsz:8} {bsz:8} {nd:8}  {fn:>9} {ipc:>9} {od:>6}")
    # merge-lane.sh parses the FIRST /^TOTAL/ line's "<N> of <M>" -- keep it first and unchanged.
    print(f"TOTAL {len(rows)} DIFF modules: {tb} differing bytes; {ft - fx} of {ft} functions not exact")
    print(f"TOTAL in place: {ip} of {ft} functions in place; "
          f"order agreement {agree} of {placed} placed = {100 * agree / max(1, placed):.1f}%")
    if not write:
        return

    hist = os.path.join(ROOT, "notes", "metrics.csv")
    prev = None
    prev_mods = {}
    if os.path.exists(hist):
        with open(hist) as f:
            hrows = list(csv.DictReader(f))
        prev = hrows[-1] if hrows else None
    mdpath = os.path.join(ROOT, "notes", "metrics.md")
    if os.path.exists(mdpath):
        for line in open(mdpath):
            p = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(p) >= 5 and p[0] not in ("module", "---", "") and p[3].isdigit():
                prev_mods[p[0]] = (int(p[3]), p[4])
    ident = sum(1 for line in open(cmp_txt) if len(line.split()) >= 2 and line.split()[1] in ("IDENTICAL", "REBASED"))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    new = {"utc": now, "tip": tip, "identical": ident, "diff_modules": len(rows), "diff_bytes": tb,
           "functions_not_exact": ft - fx, "functions_total": ft,
           "functions_in_place": ip, "functions_placed": placed, "order_agree": agree}
    exists = os.path.exists(hist)
    # Preserve historical column order; append any new fields after the old ones (old rows blank).
    fields = list(new)
    old = []
    if exists:
        with open(hist) as f:
            hdr = f.readline().strip()
        if hdr:
            old = hdr.split(",")
            fields = old + [k for k in new if k not in old]
    if exists and fields != old:
        # New columns appeared: rewrite with the widened header, padding old rows (blank is fine).
        with open(hist) as f:
            oldrows = list(csv.DictReader(f))
        with open(hist, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, restval="", extrasaction="ignore")
            w.writeheader()
            for r in oldrows:
                w.writerow(r)
            w.writerow(new)
    else:
        with open(hist, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, restval="", extrasaction="ignore")
            if not exists:
                w.writeheader()
            w.writerow(new)

    def delta(cur, key):
        if not prev or prev.get(key, "") == "":
            return ""
        d = cur - int(prev[key])
        return f" ({d:+d})" if d else " (=)"

    with open(mdpath, "w") as f:
        f.write("# Byte, function, and layout metrics for non-identical modules\n\n")
        f.write(f"Generated by `make metrics` at {now}" + (f", goog-repro `{tip}`" if tip else "") +
                ". History: `notes/metrics.csv`. Change is against the previous run.\n\n")
        f.write(f"Totals: {len(rows)} modules, {tb} differing bytes{delta(tb, 'diff_bytes')}, "
                f"{ft - fx} of {ft} functions not exact{delta(ft - fx, 'functions_not_exact')}, "
                f"{ip} of {ft} in place{delta(ip, 'functions_in_place')}, "
                f"order {100 * agree / max(1, placed):.1f}% ({agree}/{placed}).\n\n")
        f.write("| module | target | built | ndiff | functions exact | in place | order | "
                "first divergence | movers (target order) | change |\n"
                "|---|---|---|---|---|---|---|---|---|---|\n")
        for key, tsz, bsz, nd, a in rows:
            if a:
                fn = f"{a['exact']}/{a['total']}"
                ipc = f"{a['inplace']}/{a['total']}"
                od = f"{100 * a['agree'] / a['placed']:.0f}% ({a['agree']}/{a['placed']})" if a["placed"] else "n/a"
                sd = fmt_secdiv(a["secdiv"])
                mv = fmt_movers(a["movers"])
            else:
                fn = ipc = od = sd = mv = "n/a"
            ch = ""
            if key in prev_mods:
                pn, pf = prev_mods[key]
                parts = []
                if nd != pn:
                    parts.append(f"bytes {nd - pn:+d}")
                if fn != pf:
                    parts.append(f"fns {pf} -> {fn}")
                ch = ", ".join(parts)
            elif prev_mods:
                ch = "new"
            f.write(f"| {key} | {tsz} | {bsz} | {nd} | {fn} | {ipc} | {od} | {sd} | {mv} | {ch} |\n")

    readme = os.path.join(ROOT, "README.md")
    if not os.path.exists(readme):
        return  # lane workspaces have no README.md; CSV + metrics.md are the deliverables there
    text = open(readme).read()
    if not rows:
        block = ("<!-- metrics:begin -->\n"
                 f"Every module byte-identical: **0** differing bytes{delta(tb, 'diff_bytes')} (as of {now}; "
                 "history: `notes/metrics.csv`).\n"
                 "<!-- metrics:end -->")
    else:
        block = None
    block = block or ("<!-- metrics:begin -->\n"
             f"Not yet byte-identical: {len(rows)} modules, **{tb}** differing bytes{delta(tb, 'diff_bytes')}, "
             f"**{ft - fx}** of {ft} functions not exact{delta(ft - fx, 'functions_not_exact')}, "
             f"**{ip}** of {ft} in place{delta(ip, 'functions_in_place')}, order {100 * agree / max(1, placed):.1f}% "
             f"(as of {now}; per module: `notes/metrics.md`, history: `notes/metrics.csv`).\n"
             "<!-- metrics:end -->")
    if "<!-- metrics:begin -->" in text:
        text = re.sub(r"<!-- metrics:begin -->.*?<!-- metrics:end -->", block, text, flags=re.S)
    else:
        text = text.replace("<!-- progress:end -->", "<!-- progress:end -->\n\n" + block, 1)
    open(readme, "w").write(text)


if __name__ == "__main__":
    main()
