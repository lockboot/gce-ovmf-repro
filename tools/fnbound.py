#!/usr/bin/env python3
"""fnbound MOD=<module> [SNAP=..] [FD=..]: split the TARGET module's .text into real functions and
pair each with a built function by evidence (referenced strings, __func__ names, GUIDs, constants,
callees) rather than by position.

Boundaries come from call targets, tail transfers (ret / unconditional jmp) and int3/nop padding, not
from the linker map (the target has no map). Pairing is name-first: an EDK2 function usually loads its
own name as the __func__ argument of a DEBUG ("PvUefi: %a Ln%d") or an ASSERT, so the target function's
name is recoverable directly from .rodata; functions with no such string fall back to shared
callees/strings/constants. Each row reports the target range, the paired built symbol, the evidence and
a confidence score, and flags when a single map/anchor window actually covers two target functions.

Reuses gapaudit.py internals (PE reader, map units, disassembly cache, built/target lookup).

Usage: python3 -I tools/fnbound.py <Module>[@GUIDPREFIX]
       python3 -I tools/fnbound.py <Module> --callgraph <BuiltSymbol>   (locate a tiny/mis-paired fn
         by call graph: all target call/jmp entries, anchored on exact-paired neighbours, confirmed
         via a caller's call target; same as LOCATE=<BuiltSymbol>)
"""
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("gapaudit", os.path.join(HERE, "gapaudit.py"))
ga = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ga)

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{2,}$")      # plausible C identifier (a __func__ string)
RAWLINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")


def raw_insns(path):
    """[(addr, mnemonic, full)] from a cached llvm-objdump listing, padding KEPT (boundary markers)."""
    out = []
    for line in open(path):
        m = RAWLINE.match(line)
        if not m:
            continue
        full = m[2].strip()                       # keep the "# 0xADDR" comment for rip_target()
        bare = re.sub(r"\s+#.*$", "", full).strip()
        out.append((int(m[1], 16), bare.split()[0] if bare else "", full))
    return out


def rip_target(ins):
    """absolute address of a '...0xADDR(%rip)... # 0xT' or 'lea 0xADDR(%rip),r # 0xT' operand, or None."""
    m = re.search(r"#\s*0x([0-9a-f]+)", ins)
    return int(m[1], 16) if m else None


def call_target(ins):
    m = re.match(r"(?:callq?|jmpq?)\s+0x([0-9a-f]+)", ins)
    return int(m[1], 16) if m else None


PROLOGUE = re.compile(r"^(pushq?\s+%(rbp|rbx|r1[2-5]|rdi|rsi)|subq?\s+\$0x[0-9a-f]+,\s*%rsp|endbr64|pushq?\s+\$0x)")


def is_pad(mn):
    return mn in ("int3", "nop") or mn.startswith("nop")


def boundaries(insns, lo, hi):
    """function start addresses within [lo, hi). A new function starts at X when X is a call target in
    range, or X is the range start, or the previous instruction ended a function (ret / unconditional
    tail jmp, or int3/nop padding) and X begins with a prologue (callee-saved push, stack frame,
    endbr64, or a push-$imm thunk)."""
    starts = {lo}
    prev_end = True       # treat the range start as following a boundary
    for a, mn, ins in insns:
        if not (lo <= a < hi):
            prev_end = is_pad(mn) or mn in ("ret", "retq") or re.match(r"^jmpq?\s", ins) is not None
            continue
        if mn.startswith("call"):
            t = call_target(ins)
            if t is not None and lo <= t < hi:
                starts.add(t)
        if prev_end and not is_pad(mn) and PROLOGUE.match(ins):
            starts.add(a)
        # a function ends on a return or an unconditional (tail) jmp; padding also separates
        prev_end = is_pad(mn) or mn in ("ret", "retq") or re.match(r"^jmpq?\s", ins) is not None
    return sorted(s for s in starts if lo <= s < hi)


def split(insns, lo, hi):
    """[(start, end, [insns])] real functions, padding dropped inside each."""
    body = [x for x in insns if lo <= x[0] < hi and x[1] not in ("int3", "nop") and not x[1].startswith("nop")]
    starts = boundaries(insns, lo, hi)
    funcs = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else hi
        fn = [x for x in body if s <= x[0] < e]
        if fn:
            funcs.append((s, e, fn))
    return funcs


def evidence(fn, reader, code_lo, code_hi):
    """(name_or_None, {strings}, {callees(addr)}, {consts}, Counter(ident->refs)) for one function.

    name = the most-frequently-referenced identifier-shaped string: a function cites its own __func__
    in every DEBUG/ASSERT, while a one-off mention of another function's name appears once."""
    import collections
    strings, callees, consts, idcount = set(), set(), set(), collections.Counter()
    for a, mn, ins in fn:
        if mn.startswith("call") or mn.startswith("jmp"):
            t = call_target(ins)
            if t is not None and code_lo <= t < code_hi:
                callees.add(t)
        rt = rip_target(ins)
        if rt is not None:
            s = reader(rt)
            if s:
                strings.add(s)
                if IDENT.match(s):
                    idcount[s] += 1
        for c in re.findall(r"\$0x([0-9a-f]{3,})", ins):
            consts.add(int(c, 16))
    name = idcount.most_common(1)[0][0] if idcount else None
    return name, strings, callees, consts, idcount


def collect(mod, snap=None, fd=None):
    """Resolve a module, disassemble target+built, and return the structured pairing for reuse.

    Returns a dict: rows [(s,e,nm,paired,conf,ev,idc)] (target functions, coalesced), bfuncs
    {name:(addr,size,lib,evidence,body)}, tins/bins (raw insns), treader/breader, pe/bpe,
    tlo/thi/blo/bhi, units, ntfuncs, used."""
    snap, fd = snap or ga.SNAP, fd or ga.FD
    work = os.path.join(ga.ROOT, ga.WORK)
    os.makedirs(os.path.join(work, "tgt"), exist_ok=True)

    name0, _, gp = mod.partition("@")
    tmods = ga.target_modules(os.path.join(ga.ROOT, fd))
    cands = [(n, g, pe) for n, g, pe in tmods if n == name0 and g.startswith(gp.upper())]
    if not cands:
        sys.exit(f"{mod}: not in target image")
    n, guid, pe = cands[0]
    efi, mapf = ga.built_paths(n, guid, snap)
    if not efi or not mapf or not os.path.exists(mapf):
        sys.exit(f"{mod}: no built .efi/.map")
    label = mod.replace("@", "_")
    tefi = os.path.join(work, "tgt", label + ".efi")
    if not os.path.exists(tefi) or open(tefi, "rb").read() != pe:
        open(tefi, "wb").write(pe)
    ts, bs = os.path.join(work, label + ".tgt.s"), os.path.join(work, label + ".built.s")
    ga.disassemble([(tefi, ts), (efi, bs)])

    tins, bins = raw_insns(ts), raw_insns(bs)
    bpe = open(efi, "rb").read()
    units, _ = ga.map_units(mapf)
    treader, breader = ga.pe_reader(pe), ga.pe_reader(bpe)

    tlo = min(a for a, _, _ in tins)
    bhi = units[-1][0] + units[-1][1]
    thi = ga.target_code_end(pe, bpe, bhi) or (max(a for a, _, _ in tins) + 1)
    blo, bhiu = units[0][0], bhi

    # built functions: ground truth from the map (addr,size,name,lib)
    bfuncs = {}
    baddr = sorted(u[0] for u in units)
    for addr, size, bn, lib, asm in units:
        body = [x for x in bins if addr <= x[0] < addr + size]
        bfuncs[bn] = (addr, size, lib, evidence(body, breader, blo, bhiu), body)
    bname_by_addr = {v[0]: k for k, v in bfuncs.items()}

    # target functions: boundary-detected, evidence-paired
    tfuncs = split(tins, tlo, thi)
    # resolve target callee addresses to built names where the layouts align by __func__ later;
    # first pass: name each target function by its own __func__ string
    rows = []
    used = set()
    for s, e, body in tfuncs:
        nm, strings, callees, consts, idc = evidence(body, treader, tlo, thi)
        ev, conf, paired = [], 0.0, None
        if nm and nm in bfuncs:
            paired, conf = nm, 1.0
            ev.append(f"__func__='{nm}'")
        else:
            best, bestsc = None, 0
            for bn, (ba, bsz, lib, bev, bbody) in bfuncs.items():
                sc = len(strings & bev[1]) * 3 + len(consts & bev[3])
                if sc > bestsc:
                    best, bestsc = bn, sc
            if best:
                paired, conf = best, min(0.9, bestsc / 6)
                ev.append(f"shared strings/consts score {bestsc}")
                if nm:
                    ev.append(f"target name-ish '{nm}' (no built symbol)")
        if paired:
            used.add(paired)
        rows.append((s, e, nm, paired, conf, ev, idc))

    # coalesce adjacent fragments that resolve to the same __func__ (an internal tail-jmp to a shared
    # epilogue can look like a boundary): they are one function.
    merged = []
    for r in rows:
        if (merged and r[4] == 1.0 and merged[-1][4] == 1.0 and r[3] == merged[-1][3]
                and r[0] == merged[-1][1]):
            p = merged[-1]
            merged[-1] = (p[0], r[1], p[2], p[3], p[4], p[5], p[6] + r[6])
        else:
            merged.append(r)
    rows = merged
    return dict(mod=mod, rows=rows, bfuncs=bfuncs, tins=tins, bins=bins, treader=treader,
                breader=breader, pe=pe, bpe=bpe, tlo=tlo, thi=thi, blo=blo, bhi=bhiu, units=units,
                ntfuncs=len(tfuncs), used=used)


def all_call_dests(insns, lo, hi):
    """Every direct call/jmp rel32 destination inside [lo,hi): the set of true function entries
    (plus internal jmp targets; callers-confirmation and the anchor window filter those out)."""
    dests = set()
    for _a, mn, ins in insns:
        if mn.startswith(("call", "jmp")):
            t = call_target(ins)
            if t is not None and lo <= t < hi:
                dests.add(t)
    return dests


def locate(d, target_name):
    """Locate a built symbol's address in the TARGET .text by call graph, for functions too small or
    too different for funcmatch to place (step (a)-(d) of the charter's locator):
      (a) true entries  = every direct call/jmp dest in the target .text;
      (b) anchors       = exact-paired (__func__, conf 1.0) functions, whose target addr is known;
      (c) window        = the target address gap between the nearest exact neighbours in BUILT order;
      (d) confirmation  = a built caller of target_name, paired to a target function whose body calls
                          one of the candidate entries -> that candidate is target_name.
    Returns (candidates_in_window, confirmed_addr_or_None, why)."""
    bfuncs, rows, tins = d["bfuncs"], d["rows"], d["tins"]
    if target_name not in bfuncs:
        sys.exit(f"{target_name}: not a built symbol in {d['mod']}")
    ta = bfuncs[target_name][0]
    order = [k for k, _ in sorted(bfuncs.items(), key=lambda kv: kv[1][0])]
    idx = order.index(target_name)

    exact_tgt = {paired: s for s, e, nm, paired, conf, ev, idc in rows if conf == 1.0 and paired}
    lo_anchor = next(((order[j], exact_tgt[order[j]]) for j in range(idx - 1, -1, -1)
                      if order[j] in exact_tgt), None)
    hi_anchor = next(((order[j], exact_tgt[order[j]]) for j in range(idx + 1, len(order))
                      if order[j] in exact_tgt), None)
    # target order may not equal built order; bracket by whichever anchors we have
    present = [a for a in (lo_anchor, hi_anchor) if a]
    wlo = min(a for _, a in present) if present else d["tlo"]
    whi = max(a for _, a in present) if present else d["thi"]
    dests = all_call_dests(tins, d["tlo"], d["thi"])
    cands = sorted(x for x in dests if wlo <= x <= whi)
    known_tgt = set(exact_tgt.values())
    confirmed, why = None, []

    # strongest signal: slide the built body's masked bytes over the target .text. A full match means
    # target_name's bytes ARE in the image at that entry (funcmatch just mis-placed it).
    bbody = bfuncs[target_name][4]
    nmask = [ga.mask(i) for _a, _mn, i in bbody]
    tmask = [ga.mask(i) for _a, _mn, i in tins]
    taddr = [a for a, _mn, _i in tins]
    run, at = ga.masked_run(nmask, tmask)
    if nmask and run == len(nmask):
        confirmed = taddr[at]
        why.append(f"masked byte-identical match ({run}/{len(nmask)} insns) at {confirmed:#x}")
    elif nmask and run >= 4:
        why.append(f"partial masked match {run}/{len(nmask)} at {taddr[at]:#x} (differs -> use caller+window)")

    # (d) caller confirmation: built callers of target_name, intersect their paired target bodies'
    # call destinations (true entries, excluding already-known exact functions).
    bcallers = [bn for bn, (ba, bsz, lib, bev, bbody2) in bfuncs.items()
                if any(call_target(i) == ta for _a, _mn, i in bbody2)]
    paired_bodies = {}
    for s, e, nm, paired, conf, ev, idc in rows:
        if paired:
            paired_bodies.setdefault(paired, []).append((s, e, conf))
    # union a caller's fragments (coalescing can split one caller into rows); intersect across
    # DISTINCT callers (a function called by several is their common unresolved callee).
    caller_set = None
    for bc in bcallers:
        bcset = set()
        for (s, e, conf) in paired_bodies.get(bc, []):
            # a CALL always targets a function entry; internal jmps (cold blocks) are not entries
            td = {call_target(i) for a, mn, i in tins if s <= a < e and mn.startswith("call")}
            td = {t for t in td if t and t in dests and t not in known_tgt}
            bcset |= td
            why.append(f"caller {bc} (conf {conf:.2f}) target@{s:#x} unresolved callees "
                       f"{sorted(hex(x) for x in td)}")
        if bcset:
            caller_set = bcset if caller_set is None else (caller_set & bcset)
    if confirmed is None and caller_set and len(caller_set) == 1:
        confirmed = next(iter(caller_set))
        why.append(f"caller-intersection pinpoints {confirmed:#x}")
    elif confirmed is None and caller_set:
        inwin = sorted(c for c in caller_set if wlo <= c <= whi)
        if len(inwin) == 1:
            confirmed = inwin[0]
            why.append(f"caller-intersection + window pinpoints {confirmed:#x}")
        else:
            # rank the caller's unresolved callees by masked similarity to the built body, so a
            # non-byte-identical tiny function still surfaces its best-matching entry.
            tfuncs = {s: (s, e) for s, e, _b in split(tins, d["tlo"], d["thi"])}
            byaddr = {a: k for k, (a, *_r) in bfuncs.items()}
            scored = []
            for c in caller_set:
                if c in byaddr:                       # a known built function entry; skip
                    continue
                se = tfuncs.get(c)
                if not se:
                    continue
                cbody = [ga.mask(i) for a, _mn, i in tins if se[0] <= a < se[1]]
                r, _ = ga.masked_run(cbody, nmask) if cbody else (0, 0)
                r2, _ = ga.masked_run(nmask, cbody) if cbody else (0, 0)
                scored.append((max(r, r2), len(cbody), c))
            scored.sort(reverse=True)
            if scored:
                best = scored[0]
                why.append("best-match caller-callees (masked run / insns / addr): "
                            + ", ".join(f"{s}/{n}@{a:#x}" for s, n, a in scored[:4]))
                # accept the top if it is a clear, size-plausible winner
                if best[0] >= 2 and abs(best[1] - len(nmask)) <= max(3, len(nmask)) and (
                        len(scored) == 1 or best[0] > scored[1][0]):
                    confirmed = best[2]
                    why.append(f"ranked best match pinpoints {confirmed:#x} "
                               f"(run {best[0]}, {best[1]} insns vs built {len(nmask)})")
    return cands, confirmed, (lo_anchor, hi_anchor), bcallers, why


def main():
    args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
    pos = [a for a in sys.argv[1:] if "=" not in a]
    mod = args.get("MOD") or (pos[0] if pos and not pos[0].startswith("-") else None)
    if not mod:
        sys.exit(__doc__)
    loc = args.get("LOCATE")
    if not loc and "--callgraph" in sys.argv:
        i = sys.argv.index("--callgraph")
        loc = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
    if loc:
        d = collect(mod, args.get("SNAP"), args.get("FD"))
        cands, confirmed, anchors, bcallers, why = locate(d, loc)
        lo_a, hi_a = anchors
        print(f"# locate {loc} in {mod}  (built @ {d['bfuncs'][loc][0]:#x}, size {d['bfuncs'][loc][1]:#x})")
        print(f"  anchors: lo={lo_a[0] + '@' + hex(lo_a[1]) if lo_a else '-'}  "
              f"hi={hi_a[0] + '@' + hex(hi_a[1]) if hi_a else '-'}")
        print(f"  built callers (exact-or-not): {sorted(bcallers) or 'none'}")
        print(f"  candidate target entries in window: {[hex(c) for c in cands] or 'none'}")
        if confirmed:
            print(f"  >> CONFIRMED target address: {confirmed:#x}")
        for w in why:
            print(f"     - {w}")
        if not confirmed and not why:
            print("  (no caller confirmation; use the candidate list with --target-range in variants.py)")
        return
    d = collect(mod, args.get("SNAP"), args.get("FD"))
    # a real "merged window" = one detected function that cites two DIFFERENT built-symbol names each
    # as a repeated __func__ (>=2 refs): two functions the boundary pass failed to separate.
    print(f"# fnbound {mod}  target .text {d['tlo']:#x}-{d['thi']:#x}  ({d['ntfuncs']} target functions, "
          f"{len(d['units'])} built)")
    for s, e, nm, paired, conf, ev, idc in d["rows"]:
        merge = ""
        funcnames = [k for k, c in idc.items() if k in d["bfuncs"] and c >= 2]
        if len(funcnames) >= 2:
            merge = f"  !! WINDOW MAY MERGE {sorted(funcnames)}"
        pz = f"{paired or '?':32}"
        print(f"  t:{s:#07x}-{e:#07x}  {pz} conf {conf:.2f}  {'; '.join(ev) or 'no evidence'}{merge}")
    unpaired = [b for b in d["bfuncs"] if b not in d["used"] and not b.startswith(("Process", "_Module"))]
    if unpaired:
        # Before calling a built symbol absent, search the target .text for its masked byte sequence:
        # a full match means its bytes ARE in the image (a name/object mis-pairing, not absent).
        tmask = [ga.mask(i) for _a, _mn, i in d["tins"]]
        taddr = [a for a, _mn, _i in d["tins"]]
        print(f"# built symbols with no target pairing ({len(unpaired)}):")
        for b in sorted(unpaired):
            _ba, _bsz, _lib, _bev, bbody = d["bfuncs"][b]
            nmask = [ga.mask(i) for _a, _mn, i in bbody]
            run, at = ga.masked_run(nmask, tmask)
            if nmask and run == len(nmask):
                tag = f"PRESENT in target @ {taddr[at]:#x} (masked byte-identical) -- mis-pairing, NOT absent"
            elif run >= 4:
                tag = f"partial match {run}/{len(nmask)} masked insns @ {taddr[at]:#x}"
            else:
                tag = f"no masked match ({run}/{len(nmask)}) -- likely genuinely absent/over-emitted"
            print(f"    {b:34} {tag}")


if __name__ == "__main__":
    main()
