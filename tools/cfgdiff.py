#!/usr/bin/env python3
"""cfgdiff.py MODULE FN [snap]: structural CFG reachability diff (image vs ours), read-only.

The per-exit behaviour audits compare return values and side effects but can miss "which calls are
reachable AFTER which" -- e.g. the image's TdxDxeEntryPoint returns right after the "Reduced VE support
enabled" DEBUG and skips the topology-enum TDCALLs, while ours falls through and issues them. The
per-exit audit marked it SAME. This tool catches that class.

What it does
------------
1. Takes a function's image/built bounds from fncmp (authoritative, independently resolved).
2. Disassembles each side, builds a basic-block CFG, and ANCHORS instructions that are observable
   events:
     - direct call   -> `call:<callee-name>`  (callee resolved via the linker map on the built side,
       via fncmp's independent image-start resolution on the image side)
     - indirect call -> `icall:<operand>`      (e.g. `icall:*0x80(%rax)` = a vtable/protocol slot)
     - string ref    -> `str:"<text>"`         (a lea of a .rodata C string / DEBUG format; needed
       because a DEBUG site lea's its format in a setup block that jmps to a shared print stub, so the
       call alone is not identifiable)
   A call anchor also carries the immediate operands set in its block (`[imm:...]`) to tell apart
   same-callee sites such as different TdCall leaves.
3. For every anchored event E it computes the set of anchored events reachable AFTER E in the CFG
   (following taken/fallthrough/jmp edges; ret and out-of-range tail-jmp are exits), then DIFFS the
   built and image reachability relations. It reports, for anchors common to both builds, the events
   reachable-after in one build but not the other -- and separately the anchors present in only one
   build.

This is a STRUCTURAL check (reachability of anchored events), not a byte or semantic check. A reported
difference means the two binaries can reach a different set of calls/strings after the same anchor --
a candidate behaviour difference to confirm by reading the source. No difference for an anchor is
evidence (not proof) that the reachable-call structure after it agrees.

Usage: python3 -I tools/cfgdiff.py <MODULE> <FN> [snap] [--verbose]
Requires `make asmdiff MOD=<MODULE>` first (same artifacts as fncmp).
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("fncmp", os.path.join(HERE, "fncmp.py"))
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

SNAP_DEFAULT = F.SNAP_DEFAULT

COND_JMP = None   # any 'j*' that is not jmp
def is_cond_jmp(mnem):
    return mnem.startswith("j") and mnem not in ("jmp", "jmpq")
def is_uncond_jmp(mnem):
    return mnem in ("jmp", "jmpq")
def is_ret(mnem):
    return mnem in ("ret", "retq", "ud2")
def is_call(mnem):
    return mnem.startswith("call")


def _imm_discriminator(seg, blk_start_i, call_i):
    """Immediate operands (pushq $x / mov* $x / movabs $x) set in the block before the call, as a sorted
    tuple of hex strings -- distinguishes same-callee sites (e.g. different TdCall leaves)."""
    import re
    imms = []
    for k in range(blk_start_i, call_i):
        bare = seg[k][3]
        for m in re.finditer(r"\$(-?0x[0-9a-f]+|-?\d+)\b", bare):
            imms.append(m.group(1))
    return tuple(sorted(set(imms)))


def _callee_universe(ctx):
    """{image_start_addr: name} for every function CALLED anywhere in the built module, resolved via
    fncmp's independent image-start resolution. Cached on ctx. Lets an image call target be named."""
    if "_cfg_callees" in ctx:
        return ctx["_cfg_callees"]
    fns = ctx["fns"]
    starts = sorted(a for a, s, n in fns)
    import bisect
    def name_at_built(addr):
        i = bisect.bisect_right(starts, addr) - 1
        if i < 0:
            return None
        a = starts[i]
        for aa, s, n in fns:
            if aa == a and a <= addr < a + s:
                return n
        return None
    called = set()
    for x in ctx["binsns"]:
        if x[5] == "branch" and is_call(x[4]) and x[6] is not None:
            nm = name_at_built(x[6])
            if nm:
                called.add(nm)
    size_of = {n: s for a, s, n in fns}
    img = {}
    intervals = []          # (img_start, img_end, name) using the built size as the window
    for nm in called:
        a, note = F.resolve_named(ctx, nm)
        if a is not None:
            img[a] = nm
            intervals.append((a, a + size_of.get(nm, 1), nm))
    intervals.sort()
    ctx["_cfg_callees"] = img
    ctx["_cfg_callee_iv"] = intervals
    ctx["_cfg_builtname"] = name_at_built
    return img


def _img_callee_name(ctx, tgt):
    """Name an image call target by containment in a resolved callee's [start,start+built_size) window;
    appends +off if the call enters past the start (an alternate entry). None if no callee contains it."""
    import bisect
    iv = ctx.get("_cfg_callee_iv", [])
    starts = [x[0] for x in iv]
    i = bisect.bisect_right(starts, tgt) - 1
    if i >= 0:
        a, b, nm = iv[i]
        if a <= tgt < b:
            return nm        # containing callee; entry offset dropped so alt-entry resolution noise
    return None              # doesn't split the same logical callee across the two builds


def side(ctx, which, A, L):
    """Build the CFG + anchored events for one side. which in {'built','image'}.
    Returns (events, reach) where events is [(addr,label,blk)] and reach maps label->set(labels)
    reachable strictly after an occurrence of that label."""
    insns = ctx["binsns"] if which == "built" else ctx["tinsns"]
    pe = ctx["bpe"] if which == "built" else ctx["tpe"]
    seg = [x for x in insns if A <= x[0] < A + L]
    if not seg:
        return [], {}, []
    aset = {x[0] for x in seg}
    idx = {x[0]: i for i, x in enumerate(seg)}

    # ---- leaders / basic blocks ----
    leaders = {seg[0][0]}
    for i, x in enumerate(seg):
        a, ilen, full, bare, mnem, kind, tgt = x
        nxt = seg[i + 1][0] if i + 1 < len(seg) else None
        if (is_cond_jmp(mnem) or is_uncond_jmp(mnem)) and kind == "branch":
            if tgt in aset:
                leaders.add(tgt)
            if nxt is not None:
                leaders.add(nxt)
        elif is_ret(mnem) and nxt is not None:
            leaders.add(nxt)
    leaders = sorted(leaders)
    lset = set(leaders)
    # block id = its leader addr; map each insn to its block
    blk_of = {}
    cur = seg[0][0]
    for x in seg:
        if x[0] in lset:
            cur = x[0]
        blk_of[x[0]] = cur
    blocks = {l: [x for x in seg if blk_of[x[0]] == l] for l in leaders}

    # ---- edges ----
    edges = {l: set() for l in leaders}
    for l in leaders:
        body = blocks[l]
        last = body[-1]
        a, ilen, full, bare, mnem, kind, tgt = last
        i = idx[a]
        nxt = seg[i + 1][0] if i + 1 < len(seg) else None
        if is_ret(mnem):
            pass  # exit
        elif is_uncond_jmp(mnem) and kind == "branch":
            if tgt in aset:
                edges[l].add(blk_of[tgt])      # in-range jmp
            # else: tail-call / jmp out of function -> exit
        elif is_cond_jmp(mnem) and kind == "branch":
            if tgt in aset:
                edges[l].add(blk_of[tgt])
            if nxt is not None:
                edges[l].add(blk_of[nxt])
        else:
            if nxt is not None:
                edges[l].add(blk_of[nxt])      # fallthrough (incl. after call)

    # ---- transitive block reachability ----
    reach_blk = {}
    def compute(l):
        seen = set()
        stack = list(edges[l])
        while stack:
            b = stack.pop()
            if b in seen:
                continue
            seen.add(b)
            stack.extend(edges[b])
        return seen
    for l in leaders:
        reach_blk[l] = compute(l)

    # ---- anchor events ----
    callees = _callee_universe(ctx)
    def label(x, blk_start_i, i):
        a, ilen, full, bare, mnem, kind, tgt = x
        if is_call(mnem):
            # name first (so we can suppress the immediate discriminator for the DEBUG family, whose
            # identity is the format string anchored separately; the level immediate is codegen-noisy)
            if kind == "branch" and tgt is not None:
                if which == "built":
                    pre = ctx.get("_cfg_builtname", lambda a: None)(tgt)
                else:
                    pre = callees.get(tgt) or _img_callee_name(ctx, tgt)
            else:
                pre = None
            is_debug = bool(pre) and (pre.startswith("Debug") or pre.startswith("LogPerformance"))
            disc = () if is_debug else _imm_discriminator(seg, blk_start_i, i)
            ds = ("[" + ",".join(disc) + "]") if disc else ""
            if kind == "branch" and tgt is not None:
                nm = pre or (f"?blt{tgt:#x}" if which == "built" else f"?img{tgt:#x}")
                return f"call:{nm}{ds}"
            # indirect
            op = bare.split(None, 1)[1] if " " in bare else bare
            return f"icall:{op}{ds}"
        if kind == "rip" and "lea" in mnem:
            cs = F.read_cstr(pe, tgt)
            if cs and 2 < len(cs) < 200 and all((9 <= b < 127) or b == 0 for b in cs[:60]):
                txt = cs.decode("ascii", "replace").replace("\n", "\\n")
                return f'str:"{txt[:48]}"'
        return None

    events = []       # (order_index, addr, label, blk)
    for l in leaders:
        body = blocks[l]
        bstart_i = idx[body[0][0]]
        for x in body:
            lab = label(x, bstart_i, idx[x[0]])
            if lab:
                events.append((idx[x[0]], x[0], lab, l))

    # ---- reachable-after, aggregated by label ----
    ev_by_blk = {}
    for oi, a, lab, blk in events:
        ev_by_blk.setdefault(blk, []).append((oi, a, lab))
    for blk in ev_by_blk:
        ev_by_blk[blk].sort()
    reach = {}
    for oi, a, lab, blk in events:
        rset = set()
        # later events in the same block
        for (oi2, a2, lab2) in ev_by_blk.get(blk, []):
            if oi2 > oi:
                rset.add(lab2)
        # events in all blocks reachable from this block's successors
        rblocks = set()
        for s in edges[blk]:
            rblocks.add(s)
            rblocks |= reach_blk[s]
        for b in rblocks:
            for (oi2, a2, lab2) in ev_by_blk.get(b, []):
                rset.add(lab2)
        reach.setdefault(lab, set()).update(rset)
    return events, reach, seg


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    verbose = "--verbose" in sys.argv
    if len(args) < 2:
        sys.exit(__doc__)
    mod, fn = args[0], args[1]
    snap = args[2] if len(args) > 2 else SNAP_DEFAULT
    ctx = F.load_module(mod, snap)
    r = F.compare(ctx, fn)
    if r.get("A_img") is None or r.get("A_blt") is None:
        sys.exit(f"[cfgdiff] {mod}.{fn}: unresolved ({r.get('note')}) -- cannot build image CFG")
    A_blt, L_blt = r["A_blt"], r["L_blt"]
    A_img, L_img = r["A_img"], r["L_img"]
    bev, breach, _ = side(ctx, "built", A_blt, L_blt)
    iev, ireach, _ = side(ctx, "image", A_img, L_img)
    blabels = {e[2] for e in bev}
    ilabels = {e[2] for e in iev}

    print(f"# cfgdiff {mod} {fn}  (snap {snap})")
    print(f"built: {A_blt:#x} size {L_blt} ({len(bev)} anchored events, {len(blabels)} distinct)")
    print(f"image: {A_img:#x} size {L_img} ({len(iev)} anchored events, {len(ilabels)} distinct)")

    only_b = sorted(blabels - ilabels)
    only_i = sorted(ilabels - blabels)
    if only_b:
        print(f"\nANCHORS ONLY IN BUILT ({len(only_b)}): a call/string reachable in ours but absent from the image fn")
        for l in only_b:
            print(f"  + {l}")
    if only_i:
        print(f"\nANCHORS ONLY IN IMAGE ({len(only_i)}): present in the image fn but not ours")
        for l in only_i:
            print(f"  - {l}")

    # label multiplicity per side; a reachability pair E->D is HIGH-CONFIDENCE only when both E and D
    # occur exactly once in each build (else "E reaches D" is a union over several sites and can differ
    # spuriously). Pairs touching a repeated label are reported separately as lower-confidence.
    import collections
    bc = collections.Counter(e[2] for e in bev)
    ic = collections.Counter(e[2] for e in iev)
    unique = {l for l in (blabels & ilabels) if bc[l] == 1 and ic[l] == 1}
    common = blabels & ilabels

    def pairs(restrict):
        out = []
        for lab in sorted(common if not restrict else unique):
            ob = sorted((breach.get(lab, set()) - ireach.get(lab, set())) & common)
            oi = sorted((ireach.get(lab, set()) - breach.get(lab, set())) & common)
            if restrict:
                ob = [d for d in ob if d in unique]
                oi = [d for d in oi if d in unique]
            if ob or oi:
                out.append((lab, ob, oi))
        return out

    hi_all = pairs(True)
    allp = pairs(False)
    amb = [(l, o, i) for (l, o, i) in allp if (l, o, i) not in hi_all]

    # Merge-block-artifact downgrade (lane4): a value-INSENSITIVE over-approximation at a status-dispatch
    # merge makes one side statically reach ~the WHOLE remainder of the function through a shared
    # conditional it never actually takes (e.g. an always-error path that our codegen routes through the
    # same `jns`/`js` test it uses for success, while the image constant-folded it to an unconditional
    # jmp). The cheap fingerprint is a one-sided reachable set that covers most of the function; a real
    # early-exit (the TdxDxe case) is a SMALL, specific delta. Downgrade the big-set ones to "read source"
    # rather than high-confidence. (A precise fix needs lightweight sign/constant tracking of the tested
    # value along the incoming edge; this is the size heuristic only.)
    # a targeted early-exit removes a SMALL specific cluster (TdxDxe: ~8); a merge-block artifact exposes
    # a big chunk of the remainder (InstallQemu bus-errors: ~26). Threshold = an absolute floor OR'd with
    # a fraction of the common anchors (so it scales with function size but a small delta always survives).
    big = max(15, int(0.2 * len(common)))
    hi = [(l, o, i) for (l, o, i) in hi_all if max(len(o), len(i)) < big]
    artifact = [(l, o, i) for (l, o, i) in hi_all if max(len(o), len(i)) >= big]

    if hi:
        print(f"\nREACHABILITY DIFFERENCES — high confidence ({len(hi)} anchors, both endpoints unique in each build):")
        for lab, ob, oi in hi:
            print(f"\n  after {lab}:")
            for d in ob:
                print(f"      built-only reaches -> {d}")
            for d in oi:
                print(f"      image-only reaches -> {d}")
    else:
        print("\nREACHABILITY: no high-confidence difference (unique anchors agree on reachable-after sets).")
    if artifact:
        print(f"\nLIKELY MERGE-BLOCK ARTIFACTS ({len(artifact)} anchors): one side statically reaches ~the whole "
              f"function (>= {big}/{len(common)} anchors) through a shared conditional — value-insensitive "
              f"over-approximation at a status-dispatch merge, NOT a targeted early-exit. Read the source:")
        for lab, ob, oi in artifact:
            print(f"  after {lab}:  built-only {len(ob)}, image-only {len(oi)} anchors (whole-remainder shape)")
    if amb:
        print(f"\nlower-confidence ({len(amb)} anchors involve a repeated label; reachability is a union — read before trusting):")
        for lab, ob, oi in amb:
            seg_b = (" b-only:" + ",".join(d[:40] for d in ob)) if ob else ""
            seg_i = (" i-only:" + ",".join(d[:40] for d in oi)) if oi else ""
            print(f"  after {lab[:46]}:{seg_b}{seg_i}")

    if verbose:
        print("\n--- built anchored events (in order) ---")
        for oi, a, lab, blk in bev:
            print(f"  {a:#x} [{blk:#x}] {lab}")
        print("\n--- image anchored events (in order) ---")
        for oi, a, lab, blk in iev:
            print(f"  {a:#x} [{blk:#x}] {lab}")


if __name__ == "__main__":
    main()
