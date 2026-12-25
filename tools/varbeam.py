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
    report = os.path.join(V.ROOT, "out", "variants", runname, "report.txt")
    rows = {}
    if not os.path.exists(report):
        return rows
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
    return rows


def rank_key(r):
    """Rank (lane1): bytes-exact first, then SIZE-EXACT as a BOOLEAN (dsize==0 stops the cascade), then
    SIMILARITY, then d-ins and the masked insn/imm tie-breaks, with |dsize| magnitude only as a final
    tie-break. Ranking |dsize| magnitude before sim used to pick a worse-sim variant for a few bytes of
    size (e.g. Dir.rbp |dsize|5/sim0.706 over Remaining.rbx |dsize|7/sim0.824); sim now decides among
    non-size-exact variants. dsize unknown sorts last."""
    dsize = abs(r["dsize"]) if r.get("dsize") is not None else 1 << 30
    size_exact = r.get("dsize") == 0
    return (not r["bytes"], not size_exact, -r["sim"], r["dins"], not r["insn"], not r["imm"], dsize)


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
                max_cand, allow_unsafe):
    orig_fn = base[s:e]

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
        cand = {}        # safe_tag -> full file text to compile
        meta = {}        # safe_tag -> (fn_text, label, unsafe)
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
                    seen.add(vtext)
                    trail = (m["label"] + "+" + label) if m["label"] != "orig" else label
                    uns = m["unsafe"] or (not safe)
                    st = safe_tag(f"g{gen}.{'U.' if uns else ''}{trail}")
                    cand[st] = materialize(vtext)
                    meta[st] = (vtext, trail, uns)
                    if len(cand) >= max_cand:
                        break
                if len(cand) >= max_cand:
                    break
            if len(cand) >= max_cand:
                break
        if not cand:
            print(f"# gen {gen}: no new line-neutral candidates; stopping.")
            break
        d = os.path.join(V.ROOT, "out", "varbeam", f"{mod}.{func}", f"gen{gen}")
        write_variants(d, cand)
        runname = f"vb.{mod}.{func}.g{gen}"
        print(f"# gen {gen}: compiling {len(cand)} candidates ...")
        rows = score_dir(mod, func, d, runname, snap, tr)
        # fold scored candidates into member records
        gen_members = []
        for st, row in rows.items():
            if st in meta:
                vtext, trail, uns = meta[st]
                gen_members.append({"text": vtext, "label": trail, "row": row, "unsafe": uns})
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
        print(f"# gen {gen} best: {gbest['label']}  d-ins {gbest['row']['dins']}  "
              f"dsize {gbest['row'].get('dsize')}  sim {gbest['row']['sim']:.3f}")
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
    ap.add_argument("--no-recapture", action="store_true",
                    help="reuse the cached capture instead of refreshing it against the current build")
    args = ap.parse_args()

    rules = set(r for r in args.rules.split(",") if r)
    tr = V.rng(args.target_range) if args.target_range else None
    # Recapture by default so the single-TU baseline matches the CURRENT build/image; a stale ctx
    # makes the _orig GATE differ and every d-ins unreliable.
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

    best, orig_fn = beam_search(args.module, args.function, base, s, e, sfunc, ops, tr,
                                args.snap, args.beam, args.gens, args.allow_line_shift,
                                args.max_cand, args.unsafe)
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
