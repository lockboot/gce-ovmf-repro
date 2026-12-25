#!/usr/bin/env python3
"""blockers.py MODULE [snap] | all [snap]: enumerate EVERY byte-level blocker between a module and
byte-identical, each one classified and attributed, so "what stands between this module and IDENTICAL"
is a work list rather than a pile of differing bytes.

Why this exists
---------------
metrics.md lists a module's differing-byte count, its non-exact functions and its order movers, but it
never turns those into a closed account of every difference. A single link-order mover can make tens of
thousands of bytes differ (every function after it shifts), and that cascade drowns the one real problem.
This tool subtracts the cascade: it attributes every differing byte to a root cause, and names the small
set of things that, once fixed, make the module byte-identical.

What it reports (per module)
----------------------------
1. NON-EXACT FUNCTIONS  -- from fncmp (the authoritative relocated-byte comparator), not funcmatch's
   masked check: each with own-size delta and divergent-instruction count. These are real code blockers.
2. ORDER MOVERS         -- functions that are byte-exact but sit in a different .text order than the
   image (LCS of fncmp-resolved image order vs built order). The ROOT CAUSE of displacement.
3. DISPLACEMENT          -- functions that are byte-exact but shifted; their raw-byte differences are
   explained purely by the size/order changes ahead of them. The per-function shift is computed and
   these are reported as explained, NOT as separate problems.
4. UNEXPLAINED REMAINDER -- every differing byte not covered by 1-3, grouped by PE section (headers,
   .text padding/data, .rodata, .data, .reloc, debug), each with offset, size and the covering symbol.
   Layout-driven sections (.reloc, headers, debug directory) are labelled as such.
5. VERDICT               -- one line: "IDENTICAL once: <list>" (the minimal work list), or the
   unexplained residue if the account does not close.

Trust: function verdicts come from fncmp.compare_entry (BUILT bounds from the linker map; IMAGE bounds
from independently resolved prologues; relocated-byte comparison). UNRESOLVED functions are fncmp's own
blind spots and are reported as UNVERIFIED, never silently folded into "exact".

Read-only. Requires `make asmdiff MOD=<MODULE>` first (uses out/<snap>/diff/*.s and the .efi files).
Resolves out/ relative to the CURRENT DIRECTORY (like fncmp), so run it from the worktree root whose
build you want to inspect -- main's copy run from another worktree reads THAT worktree's out/.
Usage: python3 -I tools/blockers.py <MODULE|all> [snap]
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fncmp = _load("fncmp")
metrics = _load("metrics")
targetorder = _load("targetorder")
ga = fncmp.ga

SNAP_DEFAULT = "clang-llvmorg-24-init-211-g4584a648-1"

# PE sections whose byte differences are a CONSEQUENCE of .text layout (addresses/sizes shifting), not
# independent content to reconstruct. Differences here are expected once anything in .text moves.
LAYOUT_DRIVEN = {".reloc", "(headers)", ".debug", "/4", ".debug_", "DEBUG"}


def dstr(d):
    if d is None:
        return "?"
    return "+0" if d == 0 else (f"+0x{d:x}" if d > 0 else f"-0x{-d:x}")


def text_va(pe):
    """VirtualAddress of the first (code) section; objdump addr = imagebase + va."""
    base, secs = ga.pe_sections(pe)       # secs entries are (vsize, va, rawsize, rawoff)
    return base + secs[0][1]


def named_sections(pe):
    """[(name, va_off_from_base, raw_off, raw_size)] plus a synthetic ('(headers)', 0, 0, first_ro)."""
    out = []
    base, secs = ga.pe_sections(pe)
    first_ro = min((ro for _vs, _va, rs, ro in secs if rs), default=0)
    out.append(("(headers)", 0, 0, first_ro))
    # names are dropped by ga.pe_sections; re-read them the way metrics does
    for name, va, ro, rs in metrics.pe_sections_va(pe):
        out.append((name, va, ro, rs))
    return out


def reloc_bytes(pe):
    """Set of every RVA covered by a base relocation fixup. A DIR64 fixup rewrites 8 bytes with an
    absolute address, so those bytes DIFFER between two builds whenever anything they point at moves --
    a layout consequence, not independent content. We expand each fixup to the bytes it rewrites."""
    cov = set()
    for name, va, ro, rs in metrics.pe_sections_va(pe):
        if name != ".reloc" or rs == 0:
            continue
        blob = pe[ro:ro + rs]
        i = 0
        while i + 8 <= len(blob):
            import struct
            page, size = struct.unpack_from("<II", blob, i)
            if size < 8 or i + size > len(blob):
                break
            for j in range(i + 8, i + size, 2):
                (ent,) = struct.unpack_from("<H", blob, j)
                typ, off = ent >> 12, ent & 0xFFF
                if typ == 0:            # ABSOLUTE padding entry
                    continue
                width = 8 if typ == 10 else (4 if typ == 3 else 2)
                for w in range(width):
                    cov.add(page + off + w)
            i += size
    return cov


def masked_exact_set(mod, snap):
    """Names funcmatch.py calls EXACT (masked-exact) for a module -- used to demote fncmp UNRESOLVED
    functions that funcmatch can place and prove byte-exact (fncmp's blind spots, not blockers)."""
    import re
    import subprocess
    d = f"out/{snap}"
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "funcmatch.py"),
                        f"{d}/diff/{mod}.tgt.s", f"{d}/diff/{mod}.built.s", f"{d}/{mod}.map"],
                       capture_output=True, text=True)
    return {m.group(1) for ln in (r.stdout + r.stderr).splitlines()
            if (m := re.match(r"\s*EXACT\s+(\S+)", ln))}


def classify_functions(ctx):
    """Run fncmp over every map function. Returns (rows, order_info).
    rows: list of dicts {name, status, delta, ndiff, A_blt, A_img, boff, ioff, shift}."""
    tv_b, tv_i = text_va(ctx["bpe"]), text_va(ctx["tpe"])
    rows = []
    for bi, (A_blt, L, name) in enumerate(ctx["fns"]):
        if L == 0:
            continue
        r = fncmp.compare_entry(ctx, bi)
        A_img = r.get("A_img")
        boff = A_blt - tv_b
        ioff = (A_img - tv_i) if A_img is not None else None
        shift = (boff - ioff) if ioff is not None else None
        rows.append(dict(name=name, status=r["status"], delta=r.get("delta"),
                         ndiff=r.get("ndiff", 0), A_blt=A_blt, A_img=A_img,
                         boff=boff, ioff=ioff, shift=shift,
                         first_div=r.get("first_div"), note=r.get("note", "")))
    # order agreement over functions fncmp could place as EXACT (byte-exact, resolved both sides)
    placed = [r for r in rows if r["status"] == "EXACT" and r["ioff"] is not None]
    built_order = [r["name"] for r in sorted(placed, key=lambda r: r["boff"])]
    image_order = [r["name"] for r in sorted(placed, key=lambda r: r["ioff"])]
    keep = set(targetorder.lcs_members(built_order, image_order))
    movers = [r for r in sorted(placed, key=lambda r: r["ioff"]) if r["name"] not in keep]
    return rows, dict(placed=len(placed), agree=len(keep), movers=movers)


def text_window(ctx):
    """(built .text file range, target .text file range) as (ro, ro+rs) for residual accounting."""
    def win(pe):
        _b, secs = ga.pe_sections(pe)
        vs, va, rs, ro = secs[0]
        return ro, ro + min(vs, rs)
    return win(ctx["bpe"]), win(ctx["tpe"])


def section_residuals(ctx, syms):
    """For every built section, the differing bytes vs the same-named target section, split into
    layout-driven bytes (inside a base-relocation fixup -- an absolute address that moved) and genuine
    CONTENT bytes, with first content offset, covering symbol and size delta. .text is handled by the
    function account, so it is skipped here."""
    bpe, tpe = ctx["bpe"], ctx["tpe"]
    cov = reloc_bytes(bpe)
    tsec = {n: (va, ro, rs) for n, va, ro, rs in named_sections(tpe)}
    out = []
    for name, va, ro, rs in named_sections(bpe):
        if name == ".text":
            continue
        sect_layout = any(k in name for k in LAYOUT_DRIVEN) or name in LAYOUT_DRIVEN
        tv = tsec.get(name)
        if tv is None:
            out.append(dict(name=name, missing=True, nd=rs, ndc=0 if sect_layout else rs, ndr=rs if sect_layout else 0,
                            first=ro, rva=va, sym="?", dsize=rs, layout=sect_layout))
            continue
        _tva, tro, trs = tv
        n = min(rs, trs)
        ndr = ndc = 0        # reloc-covered (layout) vs content differing bytes
        first = None
        for i in range(n):
            if bpe[ro + i] != tpe[tro + i]:
                rva = va + i
                if sect_layout or rva in cov:
                    ndr += 1
                else:
                    ndc += 1
                    if first is None:
                        first = i
        dsize = rs - trs
        nd = ndr + ndc
        if nd == 0 and dsize == 0:
            continue
        frva = va + (first if first is not None else 0)
        sym = metrics.sym_at(syms, frva) or "?"
        layout = (ndc == 0 and dsize == 0)
        out.append(dict(name=name, missing=False, nd=nd, ndc=ndc, ndr=ndr,
                        first=(ro + first) if first is not None else ro,
                        rva=frva, sym=sym, dsize=dsize, layout=layout))
    return out


def report(mod, snap):
    try:
        ctx = fncmp.load_module(mod, snap)
    except FileNotFoundError as e:
        print(f"## {mod}\nSKIPPED: {e}\n")
        return
    rows, order = classify_functions(ctx)
    mapfile = f"out/{snap}/{mod}.map"
    syms = metrics.map_symbols(mapfile)
    d = f"out/{snap}"
    # funcmatch-based placement catches movers fncmp leaves UNRESOLVED (tiny non-unique prologues),
    # e.g. PvUefiIsConfidential; cross-checked against fncmp's exactness below.
    ma = metrics.analyze(f"{d}/diff/{mod}.tgt.s", f"{d}/diff/{mod}.built.s", mapfile,
                         ctx["tpe"], ctx["bpe"])

    mex = masked_exact_set(mod, snap)   # funcmatch EXACT (masked): places tiny fns fncmp can't bound
    diff = [r for r in rows if r["status"] == "DIFF"]
    absent = [r for r in rows if r["status"] == "ABSENT"]
    exact = [r for r in rows if r["status"] == "EXACT"]
    byname = {r["name"]: r for r in rows}
    not_exact = {r["name"] for r in diff + absent}
    # UNRESOLVED = fncmp could not bound it. If funcmatch finds it masked-exact, it is almost certainly
    # byte-exact (fncmp's blind spot, not a blocker); otherwise it is genuinely unverified.
    unresolved = [r for r in rows if r["status"] == "UNRESOLVED" and r["name"] not in mex]
    unver_but_exact = [r for r in rows if r["status"] == "UNRESOLVED" and r["name"] in mex]
    # a metrics mover that fncmp proves DIFF/ABSENT belongs in section 1, not here
    movers = [(n, lib, obj) for n, (lib, obj) in ma["movers"] if n not in not_exact]
    mover_names = {n for n, _l, _o in movers}

    print(f"## {mod}")
    print(f"{len(rows)} map functions: {len(exact)} fncmp-EXACT, {len(diff)} DIFF, "
          f"{len(absent)} ABSENT, {len(unresolved) + len(unver_but_exact)} UNRESOLVED "
          f"({len(unver_but_exact)} of them funcmatch-exact, {len(unresolved)} genuinely unverified).\n")

    # 1. non-exact functions (real code blockers)
    print("### 1. Non-exact functions (fncmp)")
    if not diff and not absent:
        print("None. Every resolved function is byte-identical after relocation.\n")
    else:
        print("| function | status | own-size | divergent insns | first divergence |")
        print("|---|---|---|---|---|")
        for r in sorted(diff + absent, key=lambda r: -(r["ndiff"] or 0)):
            why = r["first_div"][3] if r["first_div"] else (r["note"] or "")
            print(f"| {r['name']} | {r['status']} | {dstr(r['delta'])} | {r['ndiff']} | {why} |")
        print()

    # 2. order movers (root cause of displacement)
    print("### 2. Order movers (byte-exact, wrong .text order)")
    if not movers:
        print(f"None. Order agreement {ma['agree']}/{ma['placed']} placed "
              f"(every byte-exact function is in image order).\n")
    else:
        print(f"Order agreement {ma['agree']}/{ma['placed']} placed. "
              f"{len(movers)} function(s) byte-exact but out of image .text order:\n")
        for n, lib, obj in movers:
            fr = byname.get(n)
            where = ""
            if fr and fr["status"] == "EXACT" and fr["shift"] is not None:
                where = f" (built off 0x{fr['boff']:x}, image off 0x{fr['ioff']:x}, shift {dstr(fr['shift'])})"
            elif fr:
                where = f" (fncmp {fr['status']}; placed by funcmatch unique-body match)"
            print(f"- **{n}** ({lib}/{obj}){where} -- body byte-exact, only its placement differs")
        print()

    # 3. displacement (explained; subtracted)
    print("### 3. Displacement (byte-exact functions shifted by the changes ahead of them)")
    shifted = [r for r in exact if r["shift"] not in (None, 0) and r["name"] not in mover_names]
    inplace = [r for r in exact if r["shift"] == 0]
    if not shifted:
        print(f"None. {len(inplace)} byte-exact functions sit at their image offset.\n")
    else:
        buckets = {}
        for r in shifted:
            buckets.setdefault(r["shift"], []).append(r["name"])
        print(f"{len(inplace)} byte-exact functions in place; {len(shifted)} shifted but byte-exact "
              "(their raw-byte differences are fully explained by the shift and are not separate "
              "problems):\n")
        for sh in sorted(buckets, key=lambda s: (s is None, s)):
            names = buckets[sh]
            ex = ", ".join(names[:4]) + (f" +{len(names) - 4} more" if len(names) > 4 else "")
            print(f"- shift {dstr(sh)}: {len(names)} function(s) ({ex})")
        print()

    # 4. unexplained remainder, by section
    print("### 4. Remaining byte differences by section")
    unexplained = []
    # .text closure guard: the first .text divergence must fall inside a function we classified
    # (a DIFF blocker, or an EXACT function displaced). If it lands in a gap or an unclassified symbol
    # (rodata/data the linker put in .text), that is hidden content -- surface it rather than miss it.
    classified = {r["name"] for r in rows}
    for sec, rva, sym in ma["secdiv"]:
        if sec == ".text" and sym not in classified and sym != "?":
            unexplained.append(dict(name=".text", nd=0, ndc=1, first=rva, sym=sym, dsize=0))
            print(f"**.text closure WARNING**: first .text divergence at 0x{rva:x} is in `{sym}`, "
                  f"which is not a classified map function -- possible hidden in-.text content.\n")
    resid = section_residuals(ctx, syms)
    if not resid:
        print("No non-.text section differs.\n")
    else:
        print("| section | diff bytes | content bytes | reloc/layout bytes | size delta | "
              "first content offset | symbol | attribution |")
        print("|---|---|---|---|---|---|---|---|")
        for s in resid:
            ndc = s.get("ndc", 0)
            if ndc or (s["dsize"] and not s["layout"]):
                unexplained.append(s)
                kind = "CONTENT (unexplained)"
            else:
                kind = "layout-driven (relocated addresses / metadata)"
            miss = " (absent in image)" if s["missing"] else ""
            foff = f"0x{s['first']:x}" if ndc else "-"
            print(f"| {s['name']}{miss} | {s['nd']} | {ndc} | {s.get('ndr', 0)} | {dstr(s['dsize'])} | "
                  f"{foff} | {s['sym'] if ndc else '-'} | {kind} |")
        print()

    # 5. verdict
    print("### 5. Verdict")
    work = []
    for r in sorted(diff + absent, key=lambda r: -(r["ndiff"] or 0)):
        work.append(f"{r['name']} ({r['status']} {dstr(r['delta'])}/{r['ndiff']})")
    for n, _lib, _obj in movers:
        work.append(f"{n} reordered to image .text position")
    for s in unexplained:
        work.append(f"{s['name']} content ({s.get('ndc', s['nd'])} bytes @0x{s['first']:x} in {s['sym']})")
    genuine_unver = [r for r in unresolved if r["name"] not in mover_names]
    if genuine_unver:
        unv = ", ".join(r["name"] for r in genuine_unver)
        work.append(f"[UNVERIFIED by fncmp AND funcmatch: {unv}]")
    if not work:
        print("**IDENTICAL** -- no blocker found (every function byte-exact and in order; "
              "all section differences layout-driven).\n")
    else:
        print("**IDENTICAL once: " + "; ".join(work) + ".**\n")


def diff_modules(snap):
    cmp_txt = f"out/{snap}/compare.txt"
    if not os.path.exists(cmp_txt):
        sys.exit(f"no {cmp_txt}; run `make compare` first")
    return list(metrics.diff_modules(cmp_txt))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    target = args[0]
    snap = args[1] if len(args) > 1 else SNAP_DEFAULT
    print(f"# Byte-level blockers (snap {snap})\n")
    if target == "all":
        for mod in diff_modules(snap):
            report(mod, snap)
    else:
        report(target, snap)


if __name__ == "__main__":
    main()
