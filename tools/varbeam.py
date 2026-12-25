#!/usr/bin/env python3
"""varbeam.py: beam-search DRIVER for a byte-exact single-function reconstruction (lane5).

Operators live in varsearch.py (lane3). This driver is operator-agnostic: it uses
varsearch.OPERATORS when present -- a list of callables each `op(fn:str) -> iterable[(label, full
function text)]` -- and otherwise assembles an operator list from varsearch's existing
SUBSTRING_RULES / WHOLETEXT_RULES / mut_earlyreturn (so the beam is testable before the new
operator API lands). Compile + per-function byte score come from variants.py.

Algorithm: maintain a K-wide beam of mutated function texts. Generation 0 is the base function.
Each generation applies every operator to every beam member's CURRENT text, producing candidate
full-text variants; rejects any variant that is not line-neutral vs the ORIGINAL base function
(so the whole mutation chain keeps every baked __LINE__) unless --allow-line-shift; dedups by
resulting text; compiles + scores all new candidates via variants.run; keeps the global top-K by
(bytes-exact, insn-exact, imm-exact, d-ins, -similarity). Stops on a bytes-exact hit, at --gens,
or when a generation adds no improvement to the beam's best score.

A hit is only a LEAD until a full build + all-consumer exact-set check confirms it (variants.run
rebuilds one TU in isolation). The emit step prints the winning mutation's source_diff.

usage:
  python3 -I tools/varbeam.py <Module> <Function> [--beam K] [--gens N] [--rules R,R,..]
      [--target-range S-E] [--snap S] [--source-func F] [--allow-line-shift] [--max-cand N]
"""
import argparse
import itertools
import os
import re
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import variants as V        # noqa: E402
import varsearch as VS      # noqa: E402

import importlib.util as _ilu  # noqa: E402
import subprocess as _sp       # noqa: E402


def fncmp_bounds(mod, fn, snap):
    """Authoritative image window [start,end) for FN via fncmp (prologue-resolved). The capture's
    target_range is only an ESTIMATE (off by ~0x10 on some functions), which makes the own-size delta
    and the target disasm window wrong; fncmp gives the true bounds. Needs `make asmdiff MOD=<mod>`."""
    try:
        sp = _ilu.spec_from_file_location("fncmp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fncmp.py"))
        F = _ilu.module_from_spec(sp); sp.loader.exec_module(F)
        _sp.run(["make", "-s", "asmdiff", f"MOD={mod}"], cwd=V.ROOT,
                stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
        r = F.compare(F.load_module(mod, snap), fn)
        if r.get("A_img") and r.get("L_img"):
            return (r["A_img"], r["A_img"] + r["L_img"])
    except Exception as e:
        print(f"# fncmp bounds unavailable ({e}); falling back to the capture estimate", file=sys.stderr)
    return None


_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"' + r"|'(?:\\.|[^'\\])*'")


def body_literals(text):
    """Every string/char literal in the function body, as a sorted multiset. A behaviour-preserving
    mutation never changes a literal -- printed output (DEBUG/ASSERT format strings) is behaviour -- so a
    candidate whose literals differ from _orig's is rejected (defence-in-depth, independent of operator
    correctness; catches e.g. an identifier rename that leaked into a format string)."""
    return sorted(_LITERAL.findall(text))


def debug_arglists(text):
    """Ordered arg list of each DEBUG((LEVEL, FMT, ...)) call (normalised), to catch DEBUG-argument
    REORDERING -- which changes which value prints at each %spec (garbage output) while leaving the
    format STRING unchanged, so the literal gate misses it. None if the parser is unavailable."""
    try:
        return [[a.strip() for a in args] for _s, _e, args in VS._debug_calls(text)]
    except Exception:
        return None


def change_fileline(parent, variant, base_line):
    """Source FILE line (1-based) of the first line that differs between a candidate and its parent --
    i.e. where in the function this mutation lands. base_line = the file line of the function's first
    line. Used to restrict operator sites to --lines A-B and to sample candidates across the function
    instead of taking the top max_cand (operators iterate top-down, so in a big function the deep
    regions never got compiled -- lane3's InstallQemu finding)."""
    pl, vl = parent.split("\n"), variant.split("\n")
    for i in range(min(len(pl), len(vl))):
        if pl[i] != vl[i]:
            return base_line + i
    return base_line + min(len(pl), len(vl))


def sample_across(cands, k):
    """Pick <=k candidates spread evenly across the function by change line (cands carry it at [3]),
    so coverage spans top/middle/deep regions rather than the first k in top-down operator order."""
    if len(cands) <= k:
        return cands
    cands = sorted(cands, key=lambda c: c[3])
    idx = [round(i * (len(cands) - 1) / (k - 1)) for i in range(k)] if k > 1 else [0]
    picked, out = set(), []
    for j in idx:
        if j not in picked:
            picked.add(j); out.append(cands[j])
    for j in range(len(cands)):              # fill any shortfall from collapsed duplicate indices
        if len(out) >= k:
            break
        if j not in picked:
            picked.add(j); out.append(cands[j])
    return out


_CALLSYM = re.compile(r"\bcallq?\s+0x[0-9a-f]+\s+<([^>+]+)")


def anchor_seq(v_s_path):
    """Ordered callee names from the function's disasm (the <Symbol> on each call) -- the single-TU,
    behaviour-preservation signal from the cvise-fncmp oracle: a mutation that adds, drops or reorders
    a call changes this, so it is not behaviour-preserving and must be rejected as a fix."""
    out = []
    for ln in open(v_s_path):
        m = _CALLSYM.search(ln)
        if m:
            out.append(m.group(1))
    return out


def positional_divergent(target_s_path, v_s_path):
    """fncmp-style divergent count: POSITIONAL instruction compare (insn k vs insn k) on norm_listing
    (which keeps registers but masks branch/rip targets), NOT difflib's subsequence match. difflib
    reports phantom gains because a small change reshuffles its longest-common-subsequence; the
    positional count sees every register/opcode divergence in place. Returns (#divergent, insn_count)."""
    t = V.norm_listing(open(target_s_path).read())
    v = V.norm_listing(open(v_s_path).read())
    d = sum(1 for a, b in zip(t, v) if a != b) + abs(len(t) - len(v))
    return d, len(v)


# ---------------------------------------------------------------- operator collection
# Operators that are NOT behaviour-preserving and must never be composed as a fix.
#   static  : static-on-local persists across calls / breaks re-entrancy (lane1).
#   types/ptypes/castparam : an integer retype/cast can truncate a real value (address, mask).
#   cpupause/cpufence : inserts a real instruction the image may not have.
# These are excluded by default; --unsafe surfaces them but only ever as LEADS (never a fix).
LEGACY_UNSAFE = {"static", "types", "ptypes", "castparam", "cpupause", "cpufence"}


def collect_operators(rules):
    """Return [(name, op, safe)] where op(fn) -> iterable[(label, full_text)] and safe is a bool.

    Prefer varsearch.OPERATORS (the lane3 full-text API); each op may carry `op.safe` (default
    True). Fall back to wrapping the existing SUBSTRING_RULES/WHOLETEXT_RULES/earlyreturn, marking
    the known behaviour-changing ones unsafe, so the driver works before the new API exists."""
    out = []
    if hasattr(VS, "OPERATORS") and VS.OPERATORS:
        for op in VS.OPERATORS:
            name = getattr(op, "__name__", str(op)).replace("mut_", "")
            if rules and name not in rules:
                continue
            safe = bool(getattr(op, "safe", True))
            out.append((name, op, safe))
        return out

    subst = getattr(VS, "SUBSTRING_RULES", {})
    whole = getattr(VS, "WHOLETEXT_RULES", {})

    def wrap_substring(fnc):
        def op(fn):
            for tag, find, repl in fnc(fn):
                text = VS.apply_sub(fn, [(find, repl)])
                if text and text != fn:
                    yield (tag, text)
        return op

    def wrap_whole(fnc):
        def op(fn):
            for tag, text, *_ in fnc(fn):
                if text and text != fn:
                    yield (tag, text)
        return op

    for name, fnc in subst.items():
        if not rules or name in rules:
            out.append((name, wrap_substring(fnc), name not in LEGACY_UNSAFE))
    for name, fnc in whole.items():
        if not rules or name in rules:
            out.append((name, wrap_whole(fnc), name not in LEGACY_UNSAFE))
    if (not rules or "earlyreturn" in rules) and hasattr(VS, "mut_earlyreturn"):
        out.append(("earlyreturn", lambda fn: VS.mut_earlyreturn(fn), True))
    return out


def is_line_neutral(orig_fn, variant_fn):
    """Reject variants that shift a baked __LINE__. Prefer varsearch.line_neutral; else fall back
    to: equal physical line count AND the same set of __LINE__/ASSERT/DEBUG line numbers."""
    if hasattr(VS, "line_neutral"):
        try:
            return VS.line_neutral(orig_fn, variant_fn)
        except Exception:
            pass
    if orig_fn.count("\n") != variant_fn.count("\n"):
        return False
    pat = re.compile(r"__LINE__|ASSERT|DEBUG\s*\(")
    sites = lambda t: [i for i, ln in enumerate(t.split("\n")) if pat.search(ln)]
    return sites(orig_fn) == sites(variant_fn)


# ---------------------------------------------------------------- compile + score
def score_dir(mod, func, d, runname, snap, tr):
    """Compile every *.c in d via variants.run; return {tag: rowdict}.

    rowdict carries byte SIZE too: `size` (the variant function's byte length) and `dsize`
    (size - target size). A variant at dsize==0 sits at the target's exact size and so stops the
    downstream byte cascade even when its bytes still differ -- see rank_key / the size objective."""
    args = types.SimpleNamespace(module=mod, function=func, variants=d, run=runname,
                                 snap=snap, target_range=tr, recapture=False, show=0)
    V.run(args)
    rdir = os.path.join(V.ROOT, "out", "variants", runname)
    report = os.path.join(rdir, "report.txt")
    rows = {}
    if not os.path.exists(report):
        return rows
    tgt_s = os.path.join(rdir, "target.s")
    for line in open(report):
        p = line.split()
        if len(p) >= 10 and p[1] in ("YES", "no") and p[2] in ("YES", "no"):
            rows[p[0]] = {"tag": p[0], "bytes": p[1] == "YES", "insn": p[2] == "YES",
                          "imm": p[3] == "YES", "sim": float(p[4]), "dins": int(p[7]),
                          "size": int(p[8]), "dsize": int(p[9])}
        elif len(p) >= 8 and p[1] in ("YES", "no") and p[2] in ("YES", "no"):
            # older variants.py report with no nbytes/dsize columns
            rows[p[0]] = {"tag": p[0], "bytes": p[1] == "YES", "insn": p[2] == "YES",
                          "imm": p[3] == "YES", "sim": float(p[4]), "dins": int(p[7]),
                          "size": None, "dsize": None}
    # fncmp-style POSITIONAL divergent (register-visible, not difflib) from the per-variant disasm --
    # this is the scorer's ranking signal, replacing the difflib d-ins/sim that reported phantom gains.
    for tag, r in rows.items():
        vs = os.path.join(rdir, tag, "v.s")
        if os.path.exists(tgt_s) and os.path.exists(vs):
            r["dpos"], _ = positional_divergent(tgt_s, vs)
            r["anchors"] = anchor_seq(vs)
        else:
            r["dpos"] = 1 << 30
            r["anchors"] = None
    return rows


def rank_key(r):
    """Rank (lane1, fncmp-style): bytes-exact first; then OWN-SIZE DELTA (|dsize|, authoritative against
    fncmp bounds) since a size change cascades the whole module; then the POSITIONAL divergent-instruction
    count on relocated bytes (dpos -- register-visible, not difflib). The difflib sim/d-ins are no longer
    ranked (lane6 showed sim reports phantom gains); masked insn/imm stay as final tie-breaks. dsize
    unknown sorts last."""
    dsize = abs(r["dsize"]) if r.get("dsize") is not None else 1 << 30
    dpos = r.get("dpos", 1 << 30)
    return (not r["bytes"], dsize, dpos, not r["insn"], not r["imm"])


def is_size_exact(r):
    return r.get("dsize") == 0


def write_variants(d, items):
    """items: {safe_tag: full_source_text}."""
    if os.path.isdir(d):
        import shutil
        shutil.rmtree(d)
    os.makedirs(d)
    for tag, text in items.items():
        open(os.path.join(d, tag + ".c"), "w", newline="").write(text.replace("\r\n", "\n"))


def safe_tag(label):
    return re.sub(r"[^A-Za-z0-9._-]", "_", label)[:120]


# ---------------------------------------------------------------- beam search
def beam_search(mod, func, base, s, e, sfunc, ops, tr, snap, beam_k, gens, allow_shift,
                max_cand, allow_unsafe, tokens=(), lines_range=None):
    orig_fn = base[s:e]
    orig_literals = body_literals(orig_fn)      # behaviour oracle refs computed once
    orig_dbgargs = debug_arglists(orig_fn)
    file_line_base = base[:s].count("\n") + 1    # 1-based file line of the function's first line

    def materialize(fn_text):
        # when mutating an inlined callee (sfunc != func), splice it back into the whole file so
        # variants.run still measures <func>'s bytes
        return (base[:s] + fn_text + base[e:]) if sfunc != func else fn_text

    # beam members: {"text","label","row","unsafe"}. unsafe = any op in the chain is not
    # behaviour-preserving (then the variant is a LEAD, never a fix).
    base_member = {"text": orig_fn, "label": "orig", "row": None, "unsafe": False}
    beam = [base_member]
    seen = {orig_fn}
    best = None
    announced_size_exact = False

    for gen in range(1, gens + 1):
        # collect ALL candidates (no top-down max_cand break), with the file line each mutation lands
        # on, then restrict to --lines and SAMPLE evenly across the scope before compiling.
        allcand = []     # (vtext, trail, uns, fline)
        for m in beam:
            for name, op, safe in ops:
                if not safe and not allow_unsafe:
                    continue
                try:
                    produced = list(op(m["text"]))
                except Exception as exc:
                    print(f"# op {name} raised on a member: {exc}", file=sys.stderr)
                    continue
                for label, vtext in produced:
                    if not vtext or vtext in seen:
                        continue
                    if not allow_shift and not is_line_neutral(orig_fn, vtext):
                        continue
                    fline = change_fileline(m["text"], vtext, file_line_base)
                    if lines_range and not (lines_range[0] <= fline <= lines_range[1]):
                        continue
                    seen.add(vtext)
                    trail = (m["label"] + "+" + label) if m["label"] != "orig" else label
                    uns = m["unsafe"] or (not safe)
                    allcand.append((vtext, trail, uns, fline))
        chosen = sample_across(allcand, max_cand)
        cand, meta = {}, {}
        for vtext, trail, uns, fline in chosen:
            st = safe_tag(f"g{gen}.{'U.' if uns else ''}{trail}")
            cand[st] = materialize(vtext)
            meta[st] = (vtext, trail, uns)
        if not cand:
            scope = f" in lines {lines_range[0]}-{lines_range[1]}" if lines_range else ""
            print(f"# gen {gen}: no new line-neutral candidates{scope}; stopping.")
            break
        if len(allcand) > len(cand):
            flo = min(c[3] for c in allcand); fhi = max(c[3] for c in allcand)
            print(f"# gen {gen}: {len(allcand)} candidates across lines {flo}-{fhi}; "
                  f"sampled {len(cand)} evenly across the scope (max-cand {max_cand})")
        d = os.path.join(V.ROOT, "out", "varbeam", f"{mod}.{func}", f"gen{gen}")
        write_variants(d, cand)
        runname = f"vb.{mod}.{func}.g{gen}"
        print(f"# gen {gen}: compiling {len(cand)} candidates ...")
        rows = score_dir(mod, func, d, runname, snap, tr)
        # Behaviour oracle (cvise-fncmp style): the _orig call-anchor sequence is the reference; a
        # candidate that adds/drops/reorders a call is NOT behaviour-preserving -> reject as a fix.
        # (outside-the-function text is unchanged by construction; tokens checked below.)
        base_anchors = (rows.get("_orig") or {}).get("anchors")
        gen_members = []
        rejected_behaviour = 0
        for st, row in rows.items():
            if st not in meta:
                continue
            vtext, trail, uns = meta[st]
            if tokens and any(t not in vtext for t in tokens):
                rejected_behaviour += 1
                continue
            if body_literals(vtext) != orig_literals:        # a string/char literal changed (printed output)
                rejected_behaviour += 1
                continue
            if "dbgargs" not in trail and debug_arglists(vtext) != orig_dbgargs:
                rejected_behaviour += 1                       # DEBUG args reordered by an op that doesn't own them
                continue
            if base_anchors is not None and row.get("anchors") is not None \
                    and row["anchors"] != base_anchors:
                rejected_behaviour += 1
                continue
            gen_members.append({"text": vtext, "label": trail, "row": row, "unsafe": uns})
        if rejected_behaviour:
            print(f"# gen {gen}: rejected {rejected_behaviour} candidate(s) that changed the call-anchor "
                  f"sequence or dropped a behaviour token (not behaviour-preserving)")
        # bytes-exact hit? prefer a SAFE (behaviour-preserving) one; an unsafe hit is a lead only.
        safe_hits = [gm for gm in gen_members if gm["row"]["bytes"] and not gm["unsafe"]]
        unsafe_hits = [gm for gm in gen_members if gm["row"]["bytes"] and gm["unsafe"]]
        if safe_hits:
            h = min(safe_hits, key=lambda gm: rank_key(gm["row"]))
            print(f"\n*** BYTES-EXACT HIT (gen {gen}, behaviour-preserving): {h['label']} ***")
            return h, orig_fn
        if unsafe_hits:
            h = min(unsafe_hits, key=lambda gm: rank_key(gm["row"]))
            print(f"\n# bytes-exact via an UNSAFE operator chain ({h['label']}) -- a LEAD, NOT a fix "
                  f"(behaviour changes). Continuing the safe search.")
        # SIZE-EXACT (bytes still differ) SAFE variants: not a full fix, but a commit candidate -- at
        # the target's size they stop the downstream cascade. Announce once; keep searching for bytes.
        if not announced_size_exact:
            size_hits = [gm for gm in gen_members if is_size_exact(gm["row"]) and not gm["unsafe"]
                         and not gm["row"]["bytes"]]
            if size_hits:
                sh = min(size_hits, key=lambda gm: rank_key(gm["row"]))
                print(f"# SIZE-EXACT (SAFE, bytes still differ): {sh['label']}  d-ins {sh['row']['dins']} "
                      f"-- a COMMIT CANDIDATE (stops the cascade). Continuing the search for bytes-exact.")
                announced_size_exact = True
        # new beam = top-K across current beam (scored) + this gen's members
        pool = [gm for gm in beam if gm["row"] is not None] + gen_members
        pool.sort(key=lambda gm: rank_key(gm["row"]))
        beam = pool[:beam_k]
        gbest = beam[0]
        print(f"# gen {gen} best: {gbest['label']}  dsize {gbest['row'].get('dsize')}  "
              f"divergent(positional) {gbest['row'].get('dpos')}  [difflib d-ins {gbest['row']['dins']}]")
        if best is not None and rank_key(gbest["row"]) >= rank_key(best["row"]):
            print(f"# gen {gen}: no improvement over previous best; stopping.")
            best = gbest
            break
        best = gbest
    return best, orig_fn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("module")
    ap.add_argument("function")
    ap.add_argument("--beam", type=int, default=8)
    ap.add_argument("--gens", type=int, default=4)
    ap.add_argument("--rules", default="", help="comma-list to restrict operators (default all)")
    ap.add_argument("--target-range", default=None)
    ap.add_argument("--snap", default=V.SNAP)
    ap.add_argument("--source-func", default=None)
    ap.add_argument("--allow-line-shift", action="store_true")
    ap.add_argument("--unsafe", action="store_true",
                    help="also compose non-behaviour-preserving operators (results are LEADS, never fixes)")
    ap.add_argument("--max-cand", type=int, default=240, help="candidate cap per generation")
    ap.add_argument("--tokens", default="", help="comma-list of substrings that MUST remain in the "
                    "function body (behaviour tokens); candidates missing any are rejected")
    ap.add_argument("--lines", default=None, help="restrict operator sites to source lines A-B (physical "
                    "line numbers in the function's source.c); candidates whose change lands outside are "
                    "dropped. Use for deep regions of a big function (e.g. InstallQemu's loader loop) that "
                    "the top-down max-cand never reached.")
    ap.add_argument("--no-recapture", action="store_true",
                    help="reuse the cached capture instead of refreshing it against the current build")
    args = ap.parse_args()

    rules = set(r for r in args.rules.split(",") if r)
    # Recapture by default so the single-TU baseline matches the CURRENT build/image; a stale ctx
    # makes the _orig GATE differ and every d-ins unreliable.
    tr = V.rng(args.target_range) if args.target_range else None
    if tr is None:
        tr = fncmp_bounds(args.module, args.function, args.snap)   # authoritative image window
        if tr:
            print(f"# image window from fncmp: {tr[0]:#x}-{tr[1]:#x}", file=sys.stderr)
    V.load_ctx(args.module, args.function, args.snap, tr, not args.no_recapture)
    cdir = V.ctx_dir(args.module, args.function)
    base = open(os.path.join(cdir, "source.c"), newline="").read().replace("\r\n", "\n")
    sfunc = args.source_func or args.function
    s, e = V.function_span(base, sfunc)

    ops = collect_operators(rules)
    n_safe = sum(1 for _, _, sf in ops if sf)
    print(f"# varbeam {args.module}.{args.function}: {len(ops)} operators ({n_safe} safe) "
          f"({'varsearch.OPERATORS' if hasattr(VS, 'OPERATORS') and VS.OPERATORS else 'legacy registries'}), "
          f"beam {args.beam}, gens {args.gens}, unsafe={'on' if args.unsafe else 'off'}")

    toks = tuple(t for t in args.tokens.split(",") if t)
    lines_range = None
    if args.lines:
        a, b = args.lines.split("-")
        lines_range = (int(a), int(b))
        print(f"# restricting operator sites to source lines {lines_range[0]}-{lines_range[1]}")
    best, orig_fn = beam_search(args.module, args.function, base, s, e, sfunc, ops, tr,
                                args.snap, args.beam, args.gens, args.allow_line_shift,
                                args.max_cand, args.unsafe, toks, lines_range)
    if not best:
        print("# no scored variant")
        return 1
    r = best["row"]
    print(f"\n# BEST: {best['label']}  bytes={r['bytes']} insn={r['insn']} imm={r['imm']} "
          f"d-ins={r['dins']} dsize={r.get('dsize')} sim={r['sim']:.3f}"
          f"{'  [UNSAFE CHAIN]' if best.get('unsafe') else ''}")
    if best.get("unsafe"):
        print("# UNSAFE operator in the chain (e.g. static-local / int-retype / inserted pause) -- this "
              "is a LEAD about the IR, NOT a behaviour-preserving fix. Do NOT apply as-is.")
    elif r["bytes"]:
        print("# BYTES-EXACT -- verify with a full build + all-consumer exact-set check before committing.")
    elif is_size_exact(r):
        print("# SIZE-EXACT (bytes still differ) -- a COMMIT CANDIDATE: at the target's exact size it "
              "stops the downstream byte cascade. SAFE + line-neutral (this chain is); full-build-verify "
              "the all-consumer exact-set before committing.")
    elif r["imm"]:
        print("# IMM-exact (masked) -- a layout/__LINE__ lead; confirm against the image.")
    elif r.get("dsize") is not None:
        print(f"# closest size delta {r['dsize']:+d} bytes (target cascade shrinks as |dsize| -> 0).")
    if best["label"] != "orig":
        try:
            diff = VS.source_diff(orig_fn, best["text"], best["label"]) if hasattr(VS, "source_diff") else None
        except Exception:
            diff = None
        if diff:
            print("\n# source diff (human-applies):\n" + diff)
        else:
            print("\n# winning function text:\n" + best["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
