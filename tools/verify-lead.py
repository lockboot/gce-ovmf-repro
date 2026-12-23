#!/usr/bin/env python3
"""verify-lead.py <Module>[@GUID8] <function> [--all]: one-command verification checklist for a
byte-exact "lead" before it goes out as a status change.

Runs the whole checklist reusing the lane tools (no reimplementation):
  1. bounds      fnbound's target range for the function; flags fragments / merged windows.
  2. presence    masked byte search of our function in the target .text (longest run); PRESENT if
                 the whole masked body is found (so it is not absent / over-emitted / unpaired).
  3. contradict  is the same (object, symbol) byte-exact in an IDENTICAL/REBASED module
                 (fnlint.identical_index), or exact in this module per funcmatch.
  4. line-only   with rip displacements + branch targets normalised and only the __LINE__ immediates
                 masked, is our body instruction-identical to the image's? Then it is pure layout;
                 prints the asserts/DEBUG __LINE__ and their deltas keyed by enclosing function
                 (DebugAssert in edx, DEBUG in r8d/r9d, via linemap).
  5. hlil        if work/hlil-export/<Module>.txt or work/lane3/hlil/<Module>.txt exists, prints the
                 image function's HLIL body next to the verdict.
  6. verdict     one of PRESENT-AND-EXACT / LAYOUT-ONLY / REGALLOC / CODE-DIFF / MIS-PAIRED.

--all runs over every non-exact function of the module and prints a one-line verdict table.

Usage:
  python3 -I tools/verify-lead.py <Module>[@GUID8] <function>
  python3 -I tools/verify-lead.py <Module>[@GUID8] --all
"""
import difflib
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


ga = _load("gapaudit")
fb = _load("fnbound")
fl = _load("fnlint")
lm = _load("linemap")

# ---------------------------------------------------------------- normalisation levels

_REGS = re.compile(
    r"%(?:r[abcd]x|r[sb]p|r[sd]i|r1[0-5][dwb]?|r[89][dwb]?|e[abcd]x|e[sb]p|e[sd]i|"
    r"[abcd][lh]|[sb]pl|[sd]il|[abcd]x|di|si|bp|sp|xmm\d+|[cdefgs]s|rip)"
)


def n1(full):
    """rip displacements + branch/call targets normalised; immediates, registers, frame kept.
    Same normalisation funcmatch uses for EXACT (address-independent instruction identity)."""
    s = re.sub(r"\s+#.*$", "", full)
    s = re.sub(r"<[^>]*>", "", s)
    s = re.sub(r"^(j\w+|callq?|jmpq?|loop\w*)\s+0x[0-9a-f]+", r"\1 @", s)
    s = re.sub(r"-?0x[0-9a-f]+\(%rip\)", "@(%rip)", s)
    return re.sub(r"\s+", " ", s).strip()


_LINEREG = re.compile(r"^(movl?\s+)\$0x[0-9a-f]+(,\s*%(?:edx|r8d|r9d|ecx))$")
_LINEPUSH = re.compile(r"^pushq?\s+\$0x[0-9a-f]+$")


def is_line_imm_pair(a, b):
    """a,b are n1-normalised; true if they differ ONLY in a __LINE__-carrying immediate
    (movl $N,%edx|%r8d|%r9d or pushq $N -- the DebugAssert/DEBUG line argument)."""
    if a == b:
        return True
    ma, mb = _LINEREG.match(a), _LINEREG.match(b)
    if ma and mb and ma.group(1, 2) == mb.group(1, 2):
        return True
    if _LINEPUSH.match(a) and _LINEPUSH.match(b):
        return True
    return False


def regmask(full):
    """ga.mask (branch@, rip@, every immediate $i, frame displacement d; registers kept) PLUS
    register names canonicalised -- so two bodies compare equal when they differ only in register
    allocation and frame layout."""
    return _REGS.sub("%r", ga.mask(full))


# ---------------------------------------------------------------- per-module context

def context(mod):
    info = fb.collect(mod)
    info["ident"] = fl.identical_index(ga.SNAP)
    info["taddrs"] = [x[0] for x in info["tins"]]
    info["tjoin1"] = "\n".join(n1(x[2]) for x in info["tins"])
    info["hlil"] = _hlil_path(mod)
    info["hlil_off"] = _hlil_offset(info["hlil"], info["taddrs"]) if info["hlil"] else 0
    return info


def _hlil_offset(path, taddrs):
    """HLIL(BN) VA minus objdump/fnbound address: both disassemble the same PE, but BN loads an
    ImageBase-0 image at 0x400000 while objdump shows RVA, so the two address spaces differ by a
    constant = (HLIL .text start) - (objdump .text start, i.e. the lowest target instruction addr)."""
    if not taddrs:
        return 0
    for line in open(path):
        m = re.search(r"0x([0-9a-f]{8})-0x[0-9a-f]{8}\s+\.text", line)
        if m:
            return int(m[1], 16) - min(taddrs)
    return 0


def _hlil_path(mod):
    base = mod.partition("@")[0]
    for p in (os.path.join(ga.ROOT, "work", "hlil-export", base + ".txt"),
              os.path.join(ga.ROOT, "work", "lane3", "hlil", base + ".txt"),
              os.path.join(ga.ROOT, "..", "hlil-export", base + ".txt"),
              os.path.join(ga.ROOT, "..", "lane3", "hlil", base + ".txt")):
        if os.path.exists(p):
            return p
    return None


def hlil_body(path, lo, hi):
    """HLIL lines whose leading address falls in [lo, hi) (objdump/BN share the image VA base)."""
    if not path or lo is None:
        return []
    out = []
    for line in open(path):
        m = re.match(r"^([0-9a-f]{8})  ", line)
        if m and lo <= int(m[1], 16) < hi:
            out.append(line.rstrip("\n"))
    return out


# ---------------------------------------------------------------- the checklist for one function

def verify(info, fn):
    r = {"fn": fn}
    bf = info["bfuncs"].get(fn)
    if not bf:
        r["verdict"] = "NOT-IN-MAP"
        r["notes"] = [f"{fn} is not a .text symbol in the built .map"]
        return r
    baddr, bsize, lib, _ev, body = bf
    r["lib"], r["baddr"], r["bsize"], r["n"] = lib, baddr, bsize, len(body)
    bn1 = [n1(x[2]) for x in body]
    bm2 = [ga.mask(x[2]) for x in body]

    # 1. bounds -------------------------------------------------------------
    rows = [row for row in info["rows"] if row[3] == fn]
    r["bounds"] = rows
    frag = len(rows) > 1
    merged = any(row[6] and len(row[6]) > 1 for row in rows)  # idc: >1 built symbol in one window
    r["frag"], r["merged"] = frag, merged

    # 2. presence -----------------------------------------------------------
    tm2 = [ga.mask(x[2]) for x in info["tins"]]
    run, at = ga.masked_run(bm2, tm2)
    r["present"] = run == len(bm2) and len(bm2) >= ga.MIN_ANCHOR
    r["run"], r["at"] = run, (info["tins"][at][0] if at >= 0 else None)

    # 3. contradiction / exact ---------------------------------------------
    r["exact"] = "\n".join(bn1) in info["tjoin1"] and len(bn1) >= 1
    r["contra"] = info["ident"].get((lib, fn))

    # target window for the alignment checks: a len(body)-sized window at the best anchor, so a
    # mis-bounded/fragmented fnbound row can't over- or under-include neighbouring code. Anchor on the
    # masked run when it is a solid fraction of the body, else on the highest-confidence fnbound row.
    taddrs = info["taddrs"]
    anchor = None
    if at >= 0 and run >= max(ga.MIN_ANCHOR, len(body) // 4):
        anchor = at
    elif rows:
        anchor = __import__("bisect").bisect_left(taddrs, max(rows, key=lambda row: row[4])[0])
    elif at >= 0:
        anchor = at
    twin = info["tins"][anchor:anchor + len(body)] if anchor is not None else []
    r["twin_range"] = (twin[0][0], twin[-1][0]) if twin else (None, None)
    tn1 = [n1(x[2]) for x in twin]

    # 4. line-only ----------------------------------------------------------
    sm = difflib.SequenceMatcher(None, tn1, bn1, autojunk=False)
    line_only = len(twin) > 0
    nontrivial = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace" and i2 - i1 == j2 - j1 and all(
                is_line_imm_pair(tn1[i1 + k], bn1[j1 + k]) for k in range(i2 - i1)):
            continue
        line_only = False
        nontrivial.append((tag, tn1[i1:i2], bn1[j1:j2]))
    r["line_only"] = line_only and not r["exact"]
    r["nontrivial"] = nontrivial

    # regalloc: identical after masking registers + frame + immediates
    tr = [regmask(x[2]) for x in twin]
    br = [regmask(x[2]) for x in body]
    smr = difflib.SequenceMatcher(None, tr, br, autojunk=False)
    r["reg_ratio"] = smr.ratio()
    r["reg_maxrun"] = max((max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in smr.get_opcodes()
                           if tag != "equal"), default=0)

    # 5. line deltas (for layout reporting) --------------------------------
    r["deltas"] = _line_deltas(info, fn, rows)

    # 6. verdict ------------------------------------------------------------
    if r["exact"]:
        r["verdict"] = "PRESENT-AND-EXACT"
    elif r["contra"]:
        r["verdict"] = "MIS-PAIRED"
        r.setdefault("notes", []).append(
            f"contradicted: (object {lib}, {fn}) is byte-exact in IDENTICAL/REBASED module {r['contra']}")
    elif len(body) < ga.MIN_ANCHOR:
        # too short to anchor/locate reliably (masked_run needs >= MIN_ANCHOR, fnbound rarely pairs
        # them); a tiny body "matches anywhere", so any non-exact verdict here is noise.
        r["verdict"] = "UNVERIFIABLE-TINY"
        r.setdefault("notes", []).append(
            f"{len(body)} insns < MIN_ANCHOR {ga.MIN_ANCHOR}: cannot locate a reliable target window")
    elif r["line_only"]:
        r["verdict"] = "LAYOUT-ONLY"
    elif twin and r["reg_ratio"] >= 0.95 and r["reg_maxrun"] <= 5:
        r["verdict"] = "REGALLOC"
    elif r["present"] and not (rows and rows[0][4] >= 1.0):
        r["verdict"] = "MIS-PAIRED"
        r.setdefault("notes", []).append(
            f"present: whole masked body is in the target .text at {r['at']:#x} (not absent)")
    else:
        r["verdict"] = "CODE-DIFF"
    return r


def _line_deltas(info, fn, rows):
    """__LINE__ deltas for the function via linemap.extract, keyed by enclosing function."""
    try:
        ta, td = lm.extract(info["tins"], info["treader"])
        ba, bd = lm.extract(info["bins"], info["breader"])
    except Exception as exc:  # linemap is best-effort for reporting
        return {"error": str(exc)}
    out = {}
    # DEBUG __LINE__ grouped by __func__
    if fn in bd or fn in td:
        pairs = lm.diff_group(td.get(fn, []), bd.get(fn, []))
        out["debug"] = (bd.get(fn, []), td.get(fn, []), pairs)
    # DebugAssert __LINE__ keyed by enclosing built unit; our unit is fn's lib/name -> asserts in range
    if rows:
        bf = info["bfuncs"][fn]
        lo, hi = bf[0], bf[0] + bf[1]
        s, e = rows[0][0], rows[0][1]
        bas = sorted(l for fdict in [ba] for lst in fdict.values() for (l, a) in lst if lo <= a < hi)
        tas = sorted(l for fdict in [ta] for lst in fdict.values() for (l, a) in lst if s <= a < e)
        if bas or tas:
            out["assert"] = (bas, tas)
    return out


# ---------------------------------------------------------------- output

def print_one(info, r):
    fn = r["fn"]
    print(f"=== {info['mod']}  {fn} ===")
    if r["verdict"] == "NOT-IN-MAP":
        print("verdict: NOT-IN-MAP -- " + r["notes"][0])
        return
    print(f"  lib={r['lib']}  built @{r['baddr']:#x} size {r['bsize']:#x} ({r['n']} insns)")
    # 1 bounds
    if r["bounds"]:
        for s, e, nm, paired, conf, ev, idc in r["bounds"]:
            tag = "FRAGMENT " if r["frag"] else ""
            tag += "MERGED-WINDOW " if r["merged"] else ""
            print(f"  1 bounds:    {tag}target 0x{s:x}-0x{e:x}  conf {conf:.2f}  [{'; '.join(ev)}]")
    else:
        print("  1 bounds:    no fnbound target row paired to this symbol")
    # 2 presence
    print(f"  2 presence:  masked run {r['run']}/{r['n']}"
          + (f" -- PRESENT at {r['at']:#x}" if r["present"] else " -- not fully present")
          + (f" (best window {r['at']:#x})" if r["at"] is not None and not r["present"] else ""))
    # 3 contradiction / exact
    print(f"  3 contradict: funcmatch-exact-in-module={r['exact']}"
          + (f"  CONTRADICTED by IDENTICAL/REBASED module {r['contra']}" if r["contra"] else "  (no IDENTICAL twin)"))
    # 4 line-only / regalloc
    print(f"  4 line-only: {r['line_only']}"
          + (f"  (reg+frame+imm match ratio {r['reg_ratio']:.3f}, longest non-reg run {r['reg_maxrun']})"
             if "reg_ratio" in r else ""))
    if r["deltas"] and "error" not in r["deltas"]:
        d = r["deltas"]
        if "assert" in d:
            bas, tas = d["assert"]
            pairs = ", ".join(f"{b}->{t}({t - b:+d})" for b, t in zip(bas, tas) if b != t) or "aligned"
            print(f"       DebugAssert __LINE__ (built->image): {pairs}")
        if "debug" in d:
            bl, tl, pr = d["debug"]
            print(f"       DEBUG __LINE__ built {[x[0] for x in bl]} vs image {[x[0] for x in tl]}")
    if r["verdict"] == "CODE-DIFF" and r["nontrivial"]:
        print("       differing instruction runs (image vs ours):")
        for tag, ti, bi in r["nontrivial"][:6]:
            for x in ti[:4]:
                print(f"         T: {x}")
            for x in bi[:4]:
                print(f"         B: {x}")
            print("         --")
    # 5 hlil
    if info["hlil"] and r["twin_range"][0] is not None:
        off = info["hlil_off"]
        s = r["twin_range"][0] + off
        e = r["twin_range"][1] + off + 1
        body = hlil_body(info["hlil"], s, e)
        rel = os.path.relpath(info["hlil"], ga.ROOT)
        if body:
            print(f"  5 hlil:      {rel}  (image 0x{s:x}-0x{e:x}, {len(body)} lines)")
            for ln in body[:60]:
                print("       " + ln)
            if len(body) > 60:
                print(f"       ... ({len(body) - 60} more)")
        else:
            print(f"  5 hlil:      {rel}  (no HLIL lines in 0x{s:x}-0x{e:x})")
    elif info["hlil"]:
        print(f"  5 hlil:      {os.path.relpath(info['hlil'], ga.ROOT)} present (no target window to slice)")
    else:
        print("  5 hlil:      (no HLIL export for this module)")
    # 6 verdict
    print(f"  6 VERDICT:   {r['verdict']}")
    for n in r.get("notes", []):
        print(f"               - {n}")


def main():
    args = [a for a in sys.argv[1:]]
    allmode = "--all" in args
    args = [a for a in args if a != "--all"]
    if not args:
        sys.exit(__doc__)
    mod = args[0]
    info = context(mod)
    if allmode:
        # every built function that is NOT funcmatch-exact
        tjoin = info["tjoin1"]
        print(f"{'function':42} {'verdict':17} notes")
        for addr, size, fn, lib, asm in sorted(info["units"], key=lambda u: u[0]):
            body = info["bfuncs"][fn][4]
            if not body:
                continue
            if "\n".join(n1(x[2]) for x in body) in tjoin:
                continue  # exact, skip
            r = verify(info, fn)
            note = (r.get("notes") or [""])[0][:60]
            print(f"{fn:42} {r['verdict']:17} {note}")
        return
    if len(args) < 2:
        sys.exit("need a <function> (or --all)")
    r = verify(info, args[1])
    print_one(info, r)


if __name__ == "__main__":
    main()
