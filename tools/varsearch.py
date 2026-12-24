#!/usr/bin/env python3
"""varsearch.py: automated source-variant search for a byte-exact reconstruction of ONE function.

Builds on tools/variants.py (the single-TU rebuild + per-function byte gate + ranking). varsearch
generates line-neutral source MUTATIONS of the function, hands them to variants.run to compile and
rank against the image, and searches combinatorially but bounded: all SINGLE mutations first, then
PAIRS of the best singles. It stops as soon as a variant is bytes-exact (d-ins 0).

Mutation rules (each line-neutral unless marked):
  types      each int local (and scalar int parameter) retyped across {UINT32,UINTN,INT32,INTN,
             UINT64,INT64}
  declorder  swap adjacent local declaration lines
  condorder  reverse / rotate the operand order of an && or || chain in an if
  assert     ASSERT_EFI_ERROR (X) <-> ASSERT (!EFI_ERROR (X))
  eqsucc     !EFI_ERROR (X) <-> (X) == EFI_SUCCESS ; EFI_ERROR (X) <-> (X) != EFI_SUCCESS
  static     add / remove STATIC on a local declaration
  earlyreturn  the variants.py if-rewrites (swap / unelse / elseify / invert) -- whole-function,
             singles only (not composed)
  cpupause   insert CpuPause (); (and a MemoryFence () variant) as the first statement of each loop
             body  -- NOT line-neutral (+1 line); a bytes-exact hit here means "a pause belongs in
             this loop", to be placed line-neutrally by hand

A hit is only a lead until it passes the full build + all-consumer exact-set check (varsearch rebuilds
one TU in isolation; it does not prove the other consumers stay exact). The report says so.

Caveats:
  - Target range: inherited from variants.py's estimate (fnbyname). For a tiny or mis-paired function
    the estimate can be wrong (e.g. a 22-insn target window against a 477-insn function => sim ~0.02,
    garbage). Pass --target-range START-END (hex, from fnbound/verify-lead) whenever the reported
    target insn count does not match the function. The GATE line still tells you the harness
    reproduces our build; a wrong target range only corrupts the ranking, not the gate.
  - Not yet implemented from lane1's rule list (add as needed): loop form (for<->while, index<->
    pointer walk), a cached pointer/address versus re-dereference (PvUefiPortIOCall's image caches a
    rip-relative base in r12; that is this rule, and the reason varsearch does not yet crack it), and
    initialiser-versus-separate-assignment placement. types/ptypes/declorder/condorder/assert/eqsucc/
    static/earlyreturn/cpupause are implemented.

usage:
  python3 -I tools/varsearch.py <Module> <Function> [--snap S] [--target-range START-END]
      [--rules r1,r2,...] [--top K] [--max-pairs N] [--singles-only] [--no-cpupause]

Run from the repo root after `make build`. Never touches edk2/.
"""
import argparse
import importlib.util
import itertools
import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


V = _load("variants")

INT_TYPES = ["UINT32", "UINTN", "INT32", "INTN", "UINT64", "INT64"]
# a local declaration line: indent, type, name, tail (";" or " = ..." or "  Name;")
_DECL = re.compile(r"^(?P<indent>\s+)(?P<type>[A-Za-z_][A-Za-z0-9_]*)(?P<sp>\s+)"
                   r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<tail>\s*(?:;|=|\[))")
_STATIC_DECL = re.compile(r"^(?P<indent>\s+)STATIC\s+(?P<rest>[A-Za-z_].*;)\s*$")


def func_body_region(fn):
    """Index of the first '{' and the matching '}' in the function text."""
    b = fn.index("{")
    depth = 0
    for i in range(b, len(fn)):
        if fn[i] == "{":
            depth += 1
        elif fn[i] == "}":
            depth -= 1
            if depth == 0:
                return b, i
    return b, len(fn) - 1


def decl_lines(fn):
    """[(line_index, match)] for each local declaration line at the top of the body."""
    lines = fn.splitlines()
    b, _ = func_body_region(fn)
    start_line = fn[:b].count("\n") + 1
    out = []
    for i in range(start_line, len(lines)):
        s = lines[i]
        if not s.strip():
            continue
        m = _DECL.match(s)
        if m and m.group("type") not in ("return", "if", "for", "while", "do", "switch"):
            out.append((i, m))
        elif out and s.strip() and not _DECL.match(s):
            break  # first non-declaration statement ends the decl block
    return out


# ---------------------------------------------------------------- substring mutations (composable)
# each yields (tag, find, replace): apply with fn.replace(find, replace, 1) when find is present.

def mut_types(fn):
    for i, m in decl_lines(fn):
        t = m.group("type")
        if t not in INT_TYPES:
            continue
        line = fn.splitlines()[i]
        for nt in INT_TYPES:
            if nt == t:
                continue
            new = line.replace(t, nt, 1)
            yield (f"type.{m.group('name')}.{nt}", line, new)


def mut_declorder(fn):
    dls = decl_lines(fn)
    lines = fn.splitlines()
    for a, b in zip(dls, dls[1:]):
        if b[0] != a[0] + 1:
            continue
        la, lb = lines[a[0]], lines[b[0]]
        yield (f"declswap.{a[1].group('name')}.{b[1].group('name')}",
               la + "\n" + lb, lb + "\n" + la)


def mut_static(fn):
    for i, m in decl_lines(fn):
        line = fn.splitlines()[i]
        yield (f"static.{m.group('name')}", line, m.group("indent") + "STATIC " + line.strip())
    for i, line in enumerate(fn.splitlines()):
        sm = _STATIC_DECL.match(line)
        if sm:
            yield (f"unstatic.{i}", line, sm.group("indent") + sm.group("rest"))


_COND = re.compile(r"if \((?P<cond>[^;{]*?(?:&&|\|\|)[^;{]*?)\)\s*\{")


def _split_ops(cond, op):
    # split a flat chain on op at depth 0 (no nested parens across the op)
    parts, depth, cur = [], 0, ""
    i = 0
    while i < len(cond):
        c = cond[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if depth == 0 and cond[i:i + 2] == op:
            parts.append(cur)
            cur = ""
            i += 2
            continue
        cur += c
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts]


def mut_condorder(fn):
    for m in _COND.finditer(fn):
        cond = m.group("cond")
        op = "&&" if "&&" in cond and "||" not in cond else ("||" if "||" in cond and "&&" not in cond else None)
        if op is None:
            continue
        ops = _split_ops(cond, op)
        if len(ops) < 2:
            continue
        glue = f" {op} "
        orig = glue.join(ops)
        seen = {orig}
        cand = [ops[::-1]]                       # reversal
        cand += [ops[k:] + ops[:k] for k in range(1, len(ops))]  # rotations
        for perm in cand:
            new = glue.join(perm)
            if new in seen:
                continue
            seen.add(new)
            yield (f"cond.{abs(hash(new)) % 10000}", orig, new)


_AEE = re.compile(r"ASSERT_EFI_ERROR \((?P<x>[^;]*?)\);")
_ANEE = re.compile(r"ASSERT \(!EFI_ERROR \((?P<x>[^;]*?)\)\);")


def mut_assert(fn):
    for m in _AEE.finditer(fn):
        yield (f"assert.plain.{abs(hash(m.group('x'))) % 10000}", m.group(0),
               f"ASSERT (!EFI_ERROR ({m.group('x')}));")
    for m in _ANEE.finditer(fn):
        yield (f"assert.efi.{abs(hash(m.group('x'))) % 10000}", m.group(0),
               f"ASSERT_EFI_ERROR ({m.group('x')});")


_NEE = re.compile(r"!EFI_ERROR \((?P<x>[A-Za-z_][A-Za-z0-9_]*)\)")
_EE = re.compile(r"(?<!!)EFI_ERROR \((?P<x>[A-Za-z_][A-Za-z0-9_]*)\)")


def mut_eqsucc(fn):
    for m in _NEE.finditer(fn):
        yield (f"eqsucc.pos.{m.group('x')}", m.group(0), f"{m.group('x')} == EFI_SUCCESS")
    for m in _EE.finditer(fn):
        if fn[m.start() - 1:m.start()] == "!":
            continue
        yield (f"eqsucc.neg.{m.group('x')}", m.group(0), f"{m.group('x')} != EFI_SUCCESS")


# scalar (by-value, non-pointer) integer parameter in a signature:  IN/OUT? TYPE Name[,)]
_PARAM = re.compile(r"(?P<pre>(?:IN|OUT|IN OUT|OPTIONAL|\s)*)(?P<type>[A-Za-z_][A-Za-z0-9_]*)"
                    r"(?P<sp>\s+)(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<tail>\s*[,)])")


def mut_ptypes(fn):
    """Retype each scalar int-by-value parameter. variants.py compares only this function's own
    object bytes, so a parameter retype that is not mirrored in callers is still a valid probe of how
    the function reads the argument (the image's r14d/r8d-is-32-bit clues point here)."""
    b, _ = func_body_region(fn)
    sig = fn[:b]
    popen = sig.index("(")
    head = sig[:popen + 1]
    params = sig[popen + 1:]
    for m in _PARAM.finditer(params):
        if "*" in m.group("pre") or m.group("type") not in INT_TYPES:
            continue
        seg = m.group(0)
        for nt in INT_TYPES:
            if nt == m.group("type"):
                continue
            new = seg.replace(m.group("type"), nt, 1)
            yield (f"ptype.{m.group('name')}.{nt}", head + params.replace(seg, new, 1) + fn[b:], None)


SUBSTRING_RULES = {
    "types": mut_types, "declorder": mut_declorder, "static": mut_static,
    "condorder": mut_condorder, "assert": mut_assert, "eqsucc": mut_eqsucc,
}
# whole-text single mutators (yield (tag, text) or (tag, text, None)); not composed into pairs
WHOLETEXT_RULES = {"ptypes": mut_ptypes}


# ---------------------------------------------------------------- whole-text mutations (not composed)
def mut_earlyreturn(fn):
    try:
        for tag, _desc, text in V.rewrites(fn, loose=True, probes=False):
            yield (f"rw.{tag}", text)
    except Exception as exc:
        print(f"# earlyreturn rewrites unavailable: {exc}", file=sys.stderr)


_LOOP = re.compile(r"(?P<indent>[ \t]*)(?:for|while) \([^\n]*\)\s*\{[ \t]*\n")


def mut_cpupause(fn):
    """NOT line-neutral: insert a pause as the first statement of each loop body."""
    for call in ("CpuPause ();", "MemoryFence ();"):
        for m in _LOOP.finditer(fn):
            ins = m.group(0) + m.group("indent") + "  " + call + "\n"
            yield (f"loop.{call.split()[0].lower()}.{m.start()}", m.group(0), ins)


# ---------------------------------------------------------------------------------- orchestration
def apply_sub(fn, muts):
    """Apply a list of (find, replace) substring edits; return None if any find is absent."""
    out = fn
    for find, repl in muts:
        if find not in out:
            return None
        out = out.replace(find, repl, 1)
    return out


def gen_singles(fn, rules, do_cpupause):
    """-> dict tag->text for every single mutation."""
    variants = {}
    subs = {}   # tag -> (find, replace) for later pairing
    for name, fnc in SUBSTRING_RULES.items():
        if name not in rules:
            continue
        for tag, find, repl in fnc(fn):
            text = apply_sub(fn, [(find, repl)])
            if text and text != fn:
                variants[tag] = text
                subs[tag] = (find, repl)
    for name, fnc in WHOLETEXT_RULES.items():
        if name not in rules:
            continue
        for tag, text, _ in fnc(fn):
            if text and text != fn:
                variants[tag] = text
    if "earlyreturn" in rules:
        for tag, text in mut_earlyreturn(fn):
            if text != fn:
                variants[tag] = text
    if do_cpupause and "cpupause" in rules:
        for tag, find, repl in mut_cpupause(fn):
            text = apply_sub(fn, [(find, repl)])
            if text and text != fn:
                variants[tag] = text
    return variants, subs


def write_variants(d, variants):
    if os.path.isdir(d):
        import shutil
        shutil.rmtree(d)
    os.makedirs(d)
    for tag, text in variants.items():
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", tag)
        open(os.path.join(d, safe + ".c"), "w", newline="").write(text.replace("\r\n", "\n"))


def run_dir(mod, fn, d, runname, snap, target_range):
    args = types.SimpleNamespace(module=mod, function=fn, variants=d, run=runname,
                                 snap=snap, target_range=target_range, recapture=False, show=0)
    V.run(args)
    report = os.path.join(V.ROOT, "out", "variants", runname, "report.txt")
    rows = []
    for line in open(report):
        p = line.split()
        if len(p) >= 8 and p[1] in ("YES", "no") and p[2] in ("YES", "no"):
            rows.append({"tag": p[0], "bytes": p[1] == "YES", "insn": p[2] == "YES",
                         "imm": p[3] == "YES", "sim": float(p[4]), "dins": int(p[7])})
    rows.sort(key=lambda r: (not r["bytes"], not r["insn"], not r["imm"], r["dins"], -r["sim"]))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("module")
    ap.add_argument("function")
    ap.add_argument("--snap", default=V.SNAP)
    ap.add_argument("--target-range", default=None)
    ap.add_argument("--rules", default="types,ptypes,declorder,static,condorder,assert,eqsucc,earlyreturn,cpupause")
    ap.add_argument("--top", type=int, default=6, help="best singles to pair")
    ap.add_argument("--max-pairs", type=int, default=60)
    ap.add_argument("--singles-only", action="store_true")
    ap.add_argument("--no-cpupause", action="store_true")
    args = ap.parse_args()
    rules = set(args.rules.split(","))
    tr = V.rng(args.target_range) if args.target_range else None

    # capture (via variants.load_ctx) and extract the function source
    V.load_ctx(args.module, args.function, args.snap, tr, False)
    cdir = V.ctx_dir(args.module, args.function)
    base = open(os.path.join(cdir, "source.c"), newline="").read().replace("\r\n", "\n")
    s, e = V.function_span(base, args.function)
    fn = base[s:e]

    singles, subs = gen_singles(fn, rules, not args.no_cpupause)
    print(f"# {args.module}.{args.function}: {len(singles)} single mutations "
          f"({len(subs)} composable) from rules {sorted(rules)}")
    if not singles:
        print("# no applicable mutations")
        return 0
    d = os.path.join(V.ROOT, "out", "varsearch", f"{args.module}.{args.function}", "singles")
    write_variants(d, singles)
    rows = run_dir(args.module, args.function, d, f"vs.{args.module}.{args.function}.singles", args.snap, tr)
    best = rows[0] if rows else None
    print(f"\n# SINGLES best: {best['tag'] if best else '-'} "
          f"(d-ins {best['dins'] if best else '-'}, sim {best['sim'] if best else '-'})")
    hit = next((r for r in rows if r["bytes"]), None)
    if hit:
        print(f"\n*** BYTES-EXACT HIT (single): {hit['tag']} ***")
        print("    verify with a full build + all-consumer exact-set check before committing.")
        return 0
    if args.singles_only:
        return 0

    # pairs of the best composable singles
    top = [r["tag"] for r in rows if r["tag"] in subs][:args.top]
    pairs = {}
    for a, b in itertools.combinations(top, 2):
        text = apply_sub(fn, [subs[a], subs[b]])
        if text and text != fn:
            pairs[f"{a}__{b}"] = text
        if len(pairs) >= args.max_pairs:
            break
    if not pairs:
        print("\n# no composable pairs")
        return 0
    print(f"\n# PAIRS: {len(pairs)} from top {len(top)} composable singles")
    d2 = os.path.join(V.ROOT, "out", "varsearch", f"{args.module}.{args.function}", "pairs")
    write_variants(d2, pairs)
    rows2 = run_dir(args.module, args.function, d2, f"vs.{args.module}.{args.function}.pairs", args.snap, tr)
    best2 = rows2[0] if rows2 else None
    print(f"\n# PAIRS best: {best2['tag'] if best2 else '-'} "
          f"(d-ins {best2['dins'] if best2 else '-'}, sim {best2['sim'] if best2 else '-'})")
    hit2 = next((r for r in rows2 if r["bytes"]), None)
    if hit2:
        print(f"\n*** BYTES-EXACT HIT (pair): {hit2['tag']} ***")
        print("    verify with a full build + all-consumer exact-set check before committing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
