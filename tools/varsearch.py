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

A type hit is a LEAD TO EXPLAIN, NOT a fix to apply blindly. A narrower type can lower d-ins while being
semantically WRONG: e.g. retyping an encryption-mask or address local to INT32/UINT32 drops the high
bits, and the TDX shared bit / SEV C-bit sits above bit 31, so the truncation would corrupt the mask
even though the byte distance improved. A better byte match from a narrowing usually means the image
treats that value differently (computed or loaded narrow at a use site, not a long-lived local of that
type) -- reproduce the image's intent, do not just change the declaration. varsearch ranks by bytes; it
does not understand semantics.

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


def mut_deadstore(fn):
    """Drop a declaration's initialiser: TYPE Name = Expr; -> TYPE Name;  Line-neutral. If the
    initialiser was live, the variant fails -Wuninitialized (compile gate rejects it); if it was a
    dead store (Name reassigned before use), the variant is valid and often unlocks a declaration-order
    change (lane4's BmEnumerateBootOptions: decl order only took effect once the dead init was gone)."""
    lines = fn.split("\n")
    for i, m in decl_lines(fn):
        line = lines[i]
        im = re.match(r"^(?P<decl>\s*[A-Za-z_][A-Za-z0-9_ ]*?\*?\s*[A-Za-z_]\w*)\s*=\s*[^;]+;\s*$", line)
        if im:
            yield (f"deadinit.{m.group('name')}", line, im.group("decl").rstrip() + ";")


def mut_castparam(fn):
    """Narrow a by-value integer parameter to the type the body immediately CASTS it to: a param used
    as (UINT32)Param (etc.) is really that narrower type, and typing the parameter so propagates to the
    CALLER's register allocation (lane4: PvUefiStreamOut/In declared Count UINTN but do
    Total = (UINT32)Count; typing the param UINT32 kept Size 32-bit in PvUefiPortIOCall and made it
    byte-exact). Run on the callee (directly or via --source-func while measuring the caller). This is a
    focused form of the `ptypes` rule - it tries only the cast-indicated type, not every int type."""
    b, _ = func_body_region(fn)
    sig = fn[:b]
    popen = sig.index("(")
    head, params = sig[:popen + 1], sig[popen + 1:]
    body = fn[b:]
    for m in _PARAM.finditer(params):
        if "*" in m.group("pre") or m.group("type") not in INT_TYPES:
            continue
        cm = re.search(rf"\(\s*(?P<t>UINT32|UINTN|INT32|INTN|UINT64|INT64)\s*\)\s*{re.escape(m.group('name'))}\b",
                       body)
        if cm and cm.group("t") != m.group("type"):
            seg = m.group(0)
            new = seg.replace(m.group("type"), cm.group("t"), 1)
            yield (f"castparam.{m.group('name')}.{cm.group('t')}",
                   head + params.replace(seg, new, 1) + body, None)


SUBSTRING_RULES = {
    "types": mut_types, "declorder": mut_declorder, "static": mut_static,
    "condorder": mut_condorder, "assert": mut_assert, "eqsucc": mut_eqsucc,
    "deadstore": mut_deadstore,
}
_INIT_DECL = re.compile(r"^(?P<indent>\s+)(?P<decl>[A-Za-z_][A-Za-z0-9_ ]*?\s+\*?(?P<name>[A-Za-z_]\w*))"
                        r"\s*=\s*(?P<expr>[^;]+);\s*$")


def _decl_block_end_line(fn):
    dls = decl_lines(fn)
    return (dls[-1][0] + 1) if dls else None


def mut_initassign(fn):
    """TYPE Name = Expr;  <->  TYPE Name;  with  Name = Expr;  as the first body statement.
    NOT line-neutral in the split direction (the image sometimes initialises at declaration, sometimes
    assigns at the top of the body: KvmDetect's two-initialiser case)."""
    lines = fn.split("\n")
    end = _decl_block_end_line(fn)
    if end is None:
        return
    # SPLIT: an initialised declaration -> bare declaration + assignment at the top of the body
    for i, m in decl_lines(fn):
        im = _INIT_DECL.match(lines[i])
        if not im:
            continue
        out = lines[:]
        out[i] = f"{im.group('indent')}{im.group('decl')};"
        indent = re.match(r"\s*", lines[end]).group(0) if end < len(lines) else im.group("indent")
        out.insert(end, f"{indent}{im.group('name')} = {im.group('expr').strip()};")
        yield (f"split.{im.group('name')}", "\n".join(out), None)
    # COMBINE: bare declaration + an assignment among the first contiguous straight-line body
    # statements (stop at the first control-flow keyword or brace, so we never pull from inside a
    # loop/if) -> initialised declaration.
    base_indent = re.match(r"\s*", lines[end]).group(0) if end and end < len(lines) else None
    straight = []
    if end is not None:
        for j in range(end, len(lines)):
            s = lines[j]
            if not s.strip():
                continue
            if re.match(r"\s*(if|for|while|do|switch|return|goto)\b", s) or "{" in s or "}" in s:
                break
            if not re.match(rf"^{re.escape(base_indent)}\S", s):   # deeper indent => nested
                break
            straight.append(j)
    for i, m in decl_lines(fn):
        name = m.group("name")
        if "=" in lines[i] or not lines[i].rstrip().endswith(";"):
            continue
        for j in straight:
            am = re.match(rf"^\s*{re.escape(name)}\s*=\s*([^;]+);\s*$", lines[j])
            if am:
                out = lines[:]
                out[i] = lines[i].rstrip()[:-1] + f" = {am.group(1).strip()};"
                del out[j]
                yield (f"combine.{name}", "\n".join(out), None)
                break


def mut_loopform(fn):
    """for (INIT; COND; INC) { BODY } <-> INIT; while (COND) { BODY INC; }  (simple loops only:
    no comma operators, no continue/break that would skip INC)."""
    for m in re.finditer(r"(?P<indent>[ \t]*)for \((?P<init>[^;]*);(?P<cond>[^;]*);(?P<inc>[^)]*)\)\s*\{",
                         fn):
        ind = m.group("indent")
        init, cond, inc = (m.group(k).strip() for k in ("init", "cond", "inc"))
        if "," in init or "," in inc or not inc:
            continue
        # find matching close brace of the for body
        bo = fn.index("{", m.start())
        depth, close = 0, None
        for k in range(bo, len(fn)):
            if fn[k] == "{":
                depth += 1
            elif fn[k] == "}":
                depth -= 1
                if depth == 0:
                    close = k
                    break
        if close is None:
            continue
        body = fn[bo + 1:close]
        if "continue" in body or "break" in body:
            continue
        initline = f"{ind}{init};\n" if init else ""
        whilehdr = f"{ind}while ({cond}) {{"
        newbody = body.rstrip("\n ") + f"\n{ind}  {inc};\n{ind}"
        new = fn[:m.start()] + initline + whilehdr + newbody + fn[close:]
        yield (f"while.{m.start()}", new, None)


def scope_names(fn):
    """Identifiers declared in the function: parameters + local variables (scalars and pointers)."""
    names = set()
    b, _ = func_body_region(fn)
    sig = fn[:fn.index("(", 0)] if "(" in fn else ""
    params = fn[fn.index("(") + 1: b]
    for m in re.finditer(r"(?:IN|OUT|IN OUT|OPTIONAL|\s)*[A-Za-z_]\w*\s+\*?\s*(?P<name>[A-Za-z_]\w*)\s*[,)]",
                         params):
        names.add(m.group("name"))
    for i, line in enumerate(fn.split("\n")):
        dm = re.match(r"^\s+[A-Za-z_][A-Za-z0-9_]*\s+\*?\s*(?P<name>[A-Za-z_]\w*)\s*(?:;|=|\[)", line)
        if dm and dm.group("name") not in ("return", "if", "for", "while", "do", "switch"):
            names.add(dm.group("name"))
    return names


def mut_cachedptr(fn):
    """Cache a repeated array base in a local pointer (the PvUefiPortIOCall shape: the image hoists a
    rip-relative table base into a register and indexes off it). For each IN-SCOPE identifier (local or
    parameter) subscripted >=2x and never written, emit a variant that declares
    __typeof__(&IDENT[0]) CachedIDENT; assigns it IDENT at the top of the body, and rewrites IDENT[...]
    to CachedIDENT[...]. NOT line-neutral (+2 lines). Only in-scope names are cached, so a struct
    field (x->Field[..]) or a macro never produces an undeclared-identifier variant."""
    b, _ = func_body_region(fn)
    scope = scope_names(fn)
    bases = {}
    for m in re.finditer(r"(?<![\w.>])(?P<id>[A-Za-z_]\w*)\s*\[", fn[b:]):
        if m.group("id") in scope:
            bases[m.group("id")] = bases.get(m.group("id"), 0) + 1
    for name, n in sorted(bases.items(), key=lambda kv: -kv[1]):
        if n < 2:
            continue
        # only cache a base that is never written in the function (a global / stable-from-entry
        # value); caching a local that is set mid-body would read it uninitialised at the top.
        if re.search(rf"(?<![\w.]){re.escape(name)}\s*(?:=[^=]|\+\+|--|\+=|-=)", fn[b:]):
            continue
        cache = f"Cached{name}"
        newbody = re.sub(rf"(?<![\w.]){re.escape(name)}\s*\[", f"{cache}[", fn[b:])
        lines = (fn[:b] + newbody).split("\n")
        e = _decl_block_end_line(fn) or (fn[:b].count("\n") + 1)
        indent = re.match(r"\s*", lines[e]).group(0) if e < len(lines) else "  "
        lines.insert(e, f"{indent}{cache} = {name};")
        lines.insert(e, f"{indent}__typeof__(&{name}[0]) {cache};")
        yield (f"cacheptr.{name}", "\n".join(lines), None)


_IF_ASSERT_FALSE = re.compile(
    r"(?P<indent>[ \t]*)if \((?P<cond>[^{;]+?)\)\s*\{[ \t]*\n[ \t]*ASSERT \(FALSE\);[ \t]*\n[ \t]*\}",
    re.M)
_ASSERT_ONE = re.compile(r"(?P<indent>[ \t]*)ASSERT \((?P<expr>[^;]+?)\);[ \t]*$", re.M)


def mut_assertblock(fn):
    """if (COND) { ASSERT (FALSE); } <-> ASSERT (!(COND));  Collapse is LINE-NEUTRAL (the one-line
    ASSERT is padded with the blank lines the block used, so an inlined callee's line count -- and the
    measuring caller's __LINE__ -- is unchanged). Expand adds two lines, so it shows as imm-exact (the
    only difference is a shifted __LINE__) rather than bytes-exact; that still tells you the form."""
    for m in _IF_ASSERT_FALSE.finditer(fn):
        pad = "\n" * m.group(0).count("\n")
        repl = f"{m.group('indent')}ASSERT (!({m.group('cond').strip()}));" + pad
        yield (f"assertcollapse.{m.start()}", fn[:m.start()] + repl + fn[m.end():], None)
    for m in _ASSERT_ONE.finditer(fn):
        expr = m.group("expr").strip()
        if expr in ("FALSE", "TRUE"):
            continue
        ind = m.group("indent")
        repl = f"{ind}if (!({expr})) {{\n{ind}  ASSERT (FALSE);\n{ind}}}"
        yield (f"assertexpand.{m.start()}", fn[:m.start()] + repl + fn[m.end():], None)


def _local_types(fn):
    """{name: declared-type-string} for locals (scalars and pointers)."""
    out = {}
    b, _ = func_body_region(fn)
    for line in fn[fn.index("(") + 1:b].split(",") + fn[b:].split("\n"):
        dm = re.match(r"^\s*(?:IN|OUT|IN OUT|OPTIONAL|\s)*(?P<type>[A-Za-z_]\w*)\s+(?P<ptr>\*?)\s*"
                      r"(?P<name>[A-Za-z_]\w*)\s*(?:;|=|\[|,|\)|$)", line)
        if dm and dm.group("type") not in ("return", "if", "for", "while", "do", "switch", "sizeof"):
            out[dm.group("name")] = dm.group("type") + (" *" if dm.group("ptr") else "")
    return out


def mut_splitvar(fn):
    """Introduce a SECOND variable initialised from an existing local and route the uses from a chosen
    point onward through it (the image sometimes keeps two live copies of a value -- e.g. a 32-bit and a
    widened copy of a size -- in separate registers; lane4's PvUefiPortIOCall). For each in-scope local
    used >=2x in the body, at a few use-boundaries, declare a copy (same type, and for an integer local
    also a UINT32 and a UINTN copy) and rewrite the later uses to it. NOT line-neutral (+1 decl)."""
    lines = fn.split("\n")
    end = _decl_block_end_line(fn) or (func_body_region(fn)[0] and fn[:func_body_region(fn)[0]].count("\n") + 1)
    types = _local_types(fn)
    for name in sorted(scope_names(fn)):
        uses = [j for j in range(end, len(lines))
                if re.search(rf"(?<![\w.]){re.escape(name)}\b", lines[j])
                and not re.match(rf"^\s*{re.escape(name)}\s*=(?!=)", lines[j])]
        if len(uses) < 2:
            continue
        t = types.get(name, "")
        casts = [("", f"__typeof__({name})")]
        if t in INT_TYPES:
            casts += [("(UINT32)", "UINT32"), ("", "UINTN")]
        for x in uses[1:][:3]:                        # split at the 2nd..4th use: Name stays live for
            after = [j for j in uses if j >= x]        # the uses before x, the copy carries those from x
            indent = re.match(r"\s*", lines[x]).group(0)
            for cast, decl in casts:
                nb = f"{name}2"
                out = lines[:]
                for j in after:
                    out[j] = re.sub(rf"(?<![\w.]){re.escape(name)}(?![\w])", nb, out[j])
                out.insert(x, f"{indent}{decl} {nb} = {cast}{name};")
                yield (f"splitvar.{name}.{x}.{decl.split('(')[0].strip() or 'same'}", "\n".join(out), None)


def mut_moveassign(fn):
    """Move a straight-line local assignment down to just before the first use of that local
    (lane3/PeiCore: an assignment's placement relative to a DEBUG/macro changes whether the load is
    scheduled before or after the macro's internal checks). Line-neutral (the line is relocated). The
    compile gate rejects a move past code that redefines the assignment's inputs."""
    lines = fn.split("\n")
    for i, line in enumerate(lines):
        am = re.match(r"^(?P<indent>\s*)(?P<name>[A-Za-z_]\w*)\s*=\s*[^;=][^;]*;\s*$", line)
        if not am:
            continue
        name = am.group("name")
        for j in range(i + 1, len(lines)):
            s = lines[j]
            if re.match(rf"^\s*{re.escape(name)}\s*=(?!=)", s):     # reassigned before use: can't move
                break
            if re.search(rf"(?<![\w.]){re.escape(name)}\b", s):     # first use of the value
                if j > i + 1 and ("{" not in "".join(lines[i + 1:j]) and "}" not in "".join(lines[i + 1:j])):
                    out = lines[:i] + lines[i + 1:j] + [line] + lines[j:]
                    yield (f"moveassign.{name}.{j}", "\n".join(out), None)
                break


def mut_uncache(fn):
    """Inverse of cachedptr: a local that is assigned a struct-field expression once and then read is
    a cached copy; replace its reads with the field access itself and drop the copy, so the field is
    re-loaded at each use (the image sometimes reloads a field after a call where we reuse a cached
    register). NOT line-neutral (-2 lines). The compile gate rejects any variant this mis-forms."""
    lines = fn.split("\n")
    for i, line in enumerate(lines):
        am = re.match(r"^\s*(?P<name>[A-Za-z_]\w*)\s*=\s*(?P<expr>[A-Za-z_][\w.>()\[\] -]*?(?:->|\.)"
                      r"[A-Za-z_]\w*(?:\[[^\]]*\])?)\s*;\s*$", line)
        if not am:
            continue
        name, expr = am.group("name"), am.group("expr").strip()
        if name not in scope_names(fn):
            continue
        if len(re.findall(rf"(?<![\w.]){re.escape(name)}\s*=(?!=)", fn)) != 1:   # assigned exactly once
            continue
        if re.search(rf"&\s*{re.escape(name)}\b", fn):                            # not address-taken
            continue
        decl = re.compile(rf"^\s+[A-Za-z_][\w ]*?\*?\s*{re.escape(name)}\s*;\s*$")
        if not any(decl.match(l) for l in lines):
            continue
        out = []
        for j, l in enumerate(lines):
            if j == i or decl.match(l):
                continue
            out.append(re.sub(rf"(?<![\w.]){re.escape(name)}(?![\w])", f"({expr})", l))
        yield (f"uncache.{name}", "\n".join(out), None)


_TERNARY = re.compile(
    r"^(?P<indent>[ \t]*)(?P<lhs>[A-Za-z_][\w.>()\[\] -]*?)\s*=\s*"
    r"(?P<cond>[^;?]+?)\s*\?\s*(?P<a>[^;:?]+?)\s*:\s*(?P<b>[^;?]+?)\s*;\s*$", re.M)


def mut_ternary(fn):
    """LHS = COND ? A : B;  ->  if (COND) { LHS = A; } else { LHS = B; }  NOT line-neutral (+4 lines),
    so only surfaces under --allow-line-shift; a bytes/imm-exact hit means the image uses the branch
    form (a cmov-vs-branch choice, e.g. the close-status fold). Simple scalar LHS/A/B only, no nested ?:."""
    for m in _TERNARY.finditer(fn):
        ind = m.group("indent")
        lhs = m.group("lhs").strip()
        repl = (f"{ind}if ({m.group('cond').strip()}) {{\n"
                f"{ind}  {lhs} = {m.group('a').strip()};\n"
                f"{ind}}} else {{\n"
                f"{ind}  {lhs} = {m.group('b').strip()};\n"
                f"{ind}}}")
        yield (f"ternary.{m.start()}", fn[:m.start()] + repl + fn[m.end():], None)


_OPERAND = (r"(?:\([A-Za-z_][\w ]*\**\)\s*)?[*&]?[A-Za-z_]\w*"
            r"(?:(?:->|\.)[A-Za-z_]\w*|\[[^\]\[]*\])*"
            r"|0[xX][0-9a-fA-F]+[uUlL]*|[0-9]+[uUlL]*")
_REL_FLIP = {"==": "==", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
_RELOP = re.compile(rf"(?P<l>{_OPERAND})\s*(?P<op>(?<![<>])(?:<=|>=|==|!=|<|>)(?![<>=]))\s*(?P<r>{_OPERAND})")


def mut_commute(fn):
    """Swap a relational comparison's operands and flip the relation (A < B -> B > A): always behaviour-
    identical, but reseats which operand clang subtracts -> the cmp operand order and cmov polarity
    (ApplyPcd's cmpw %cx,%di, FindBootCsv's loop bound, GetBootInfo's merged check). Line-neutral.
    Simple operands only (ident/member/index/cast/number); shift operators <<,>> are guarded out."""
    for m in _RELOP.finditer(fn):
        l, op, r = m.group("l").strip(), m.group("op"), m.group("r").strip()
        # guard against a match that over/under-ran a cast/call/grouping paren (lane5 saw commute emit
        # invalid C): both operands must be non-empty and balanced in () and [], and neither may contain
        # a top-level operator/comma that would mean we split a larger expression at the wrong token.
        if not l or not r:
            continue
        if l.count("(") != l.count(")") or r.count("(") != r.count(")"):
            continue
        if l.count("[") != l.count("]") or r.count("[") != r.count("]"):
            continue
        if any(bad in l or bad in r for bad in (",", ";", "?", "&&", "||")):
            continue
        new = f"{r} {_REL_FLIP[op]} {l}"
        yield (f"commute.{m.start()}", fn[:m.start()] + new + fn[m.end():], None)


_FORIDX = re.compile(r"for \((?P<i>[A-Za-z_]\w*) = 0; (?P=i) < (?P<n>[^;]+?); (?P=i)\+\+\)\s*\{")


def mut_pointerwalk(fn):
    """Index loop -> running-pointer loop (lane6's G190 shape; SAFE: same elements, same ORDER, same
    count). For `for (I = 0; I < N; I++)` whose body uses I ONLY as BASE[I] (one base array, I appearing
    nowhere else in the function body), reuse I's declaration AS the pointer: change `TYPE I;` to
    `__typeof__(&BASE[0]) I;`, the header to `for (I = BASE; I < BASE + (N); I++)`, and every BASE[I] to
    *I. Line-neutral (declaration + header + uses rewritten, no line added). The image sometimes walks a
    pointer where we index -- this reseats the index register as a pointer and drops the scaled-index
    addressing. Skipped unless I is a simple local used solely as BASE[I]."""
    b, _ = func_body_region(fn)
    body = fn[b:]
    for m in _FORIDX.finditer(fn):
        i, n = m.group("i"), m.group("n").strip()
        hdr_lo, hdr_hi = m.start() - b, m.end() - b     # the for-header's span in body coords
        idx = list(re.finditer(rf"(?<![\w.])([A-Za-z_]\w*)\s*\[\s*{re.escape(i)}\s*\]", body))
        bases = {g.group(1) for g in idx}
        if len(bases) != 1 or not idx:
            continue
        base = bases.pop()
        if base == i or base not in scope_names(fn):
            continue
        # I must appear ONLY inside BASE[I] in the body: strip the for-header and every BASE[I], then
        # I must not occur anywhere else (else it is used as an index into another array / passed along).
        rest = body[:hdr_lo] + body[hdr_hi:]
        rest = re.sub(rf"(?<![\w.]){re.escape(base)}\s*\[\s*{re.escape(i)}\s*\]", "", rest)
        rest = re.sub(rf"(?m)^\s+[A-Za-z_][\w ]*?\s+{re.escape(i)}\s*;\s*$", "", rest)  # drop I's own decl
        if re.search(rf"(?<![\w.]){re.escape(i)}(?![\w])", rest):
            continue
        decl = re.compile(rf"(?m)^(?P<ind>\s+)(?P<ty>[A-Za-z_][\w ]*?)\s+{re.escape(i)}\s*;\s*$")
        dm = decl.search(fn)
        if not dm:
            continue
        new = fn
        new = decl.sub(f"{dm.group('ind')}__typeof__(&{base}[0]) {i};", new, count=1)
        new = new.replace(m.group(0), f"for ({i} = {base}; {i} < {base} + ({n}); {i}++) {{", 1)
        new = re.sub(rf"(?<![\w.]){re.escape(base)}\s*\[\s*{re.escape(i)}\s*\]", f"*{i}", new)
        if new != fn:
            yield (f"ptrwalk.{i}.{base}", new, None)


_ASSIGN_STMT = re.compile(r"^(?P<indent>\s*)(?P<lhs>[A-Za-z_]\w*)\s*=\s*(?P<rhs>[^;=][^;]*);\s*$")


def mut_stmtswap(fn):
    """Swap two ADJACENT independent simple-assignment statements (bare-identifier LHS, no calls in the
    RHS): reorders them in source, reseating accumulator registers / store order (e.g. the local-NULL
    init block whose order sets the stack-slot zeroing order in GetBootInfo). Line-neutral. Swapped only
    when neither statement's LHS is referenced by the other, so behaviour is preserved."""
    lines = fn.split("\n")
    for i in range(len(lines) - 1):
        a, b = _ASSIGN_STMT.match(lines[i]), _ASSIGN_STMT.match(lines[i + 1])
        if not (a and b):
            continue
        if "(" in a.group("rhs") or "(" in b.group("rhs"):      # calls: ordering has side effects
            continue
        la, lb = a.group("lhs"), b.group("lhs")
        ref = lambda name, s: re.search(rf"(?<![\w.]){re.escape(name)}(?![\w])", s) is not None
        if ref(la, lines[i + 1]) or ref(lb, lines[i]):          # dependent -> order matters
            continue
        out = lines[:]
        out[i], out[i + 1] = out[i + 1], out[i]
        yield (f"stmtswap.{la}.{lb}", "\n".join(out), None)


def _debug_calls(fn):
    """Yield (inner_start, inner_end, args) for each `DEBUG ((LEVEL, FMT, ...))`: args is the top-level
    comma-split list (LEVEL, FMT, then the varargs), each piece carrying its own surrounding whitespace
    so ','.join(args) reproduces the original inner text exactly."""
    i = 0
    while True:
        j = fn.find("DEBUG ((", i)
        if j < 0:
            return
        k = j + len("DEBUG (")          # index of the inner '('
        depth, p = 0, k
        while p < len(fn):
            if fn[p] == "(":
                depth += 1
            elif fn[p] == ")":
                depth -= 1
                if depth == 0:
                    break
            p += 1
        if p >= len(fn):
            return
        inner = fn[k + 1:p]
        args, d, cur = [], 0, ""
        for c in inner:
            if c in "([{":
                d += 1
            elif c in ")]}":
                d -= 1
            if c == "," and d == 0:
                args.append(cur)
                cur = ""
            else:
                cur += c
        args.append(cur)
        yield (k + 1, p, args)
        i = p + 1


def mut_debugargs(fn):
    """Permute the trailing arguments of a multi-arg DEBUG (LEVEL and the format string stay put): the
    order the varargs are materialised shapes end-of-function live ranges / accumulator register seats
    (lane5: ApplyPcdWindowOverrides' 6-arg DEBUG). Each arg keeps its own source line, so a permutation is
    line-neutral. It CHANGES debug OUTPUT (which value prints at each %spec), so a bytes/imm-exact hit is
    the image's arg order -- vet the format still reads right (cf. lane3 G202's %c/%x dump). Yields
    pairwise swaps + reversal + rotations of the varargs (bounded)."""
    import itertools
    for start, end, args in _debug_calls(fn):
        if len(args) < 4:                       # LEVEL, FMT, + >= 2 varargs
            continue
        head, va = args[:2], args[2:]
        n = len(va)
        cand = [("swap%d_%d" % (a, b), [va[c] for c in range(n)]) for a, b in itertools.combinations(range(n), 2)]
        for lab, p in cand:                     # perform each pairwise swap
            a, b = (int(x) for x in lab[4:].split("_"))
            p[a], p[b] = p[b], p[a]
        cand.append(("rev", va[::-1]))
        cand += [("rot%d" % r, va[r:] + va[:r]) for r in range(1, n)]
        seen = {tuple(va)}
        for lab, p in cand:
            if tuple(p) in seen:
                continue
            seen.add(tuple(p))
            yield (f"dbgargs.{start}.{lab}", fn[:start] + ",".join(head + p) + fn[end:], None)


def mut_funclinkage(fn):
    """Toggle the whole FUNCTION's STATIC <-> external linkage. SAFE: it is the same function, only
    clang's emission slot / inlining changes (the [[external-linkage-emission-order]] lever that moved
    PvUefiRuntimeDxe's methods) -- do NOT confuse with the UNSAFE static-on-a-LOCAL (mut_static).
    variants.py's function_span includes the modifier lines, so `fn` begins with STATIC or the return
    type. Line-neutral: a STATIC on its own line is blanked (G166 style); an inline or added STATIC keeps
    the line. NOTE: measured in isolation this moves only THIS fn's object bytes; the emission-ORDER
    payoff needs the full-build .text check -- a varsearch hit here is a strong lead, confirm with a build.
    (Helper split/merge -- the other lane1 operator -- is intentionally omitted: it adds/removes a whole
    function, so it is whole-FILE and inherently NOT line-neutral; it cannot pass the beam's hard
    constraint and does not fit the pure op(fn)->variants contract. Do those by hand.)"""
    lines = fn.split("\n")
    for i, l in enumerate(lines):
        if l.strip():
            break
    else:
        return
    first = lines[i]
    st = first.strip()
    out = lines[:]
    if st == "STATIC":                               # own-line STATIC -> blank (external)
        out[i] = ""
        yield ("funclink.extern", "\n".join(out), None)
    elif st.startswith("STATIC "):                   # inline "STATIC TYPE" -> "TYPE" (external)
        out[i] = first.replace("STATIC ", "", 1)
        yield ("funclink.extern", "\n".join(out), None)
    elif not st.startswith(("//", "/*", "#")):       # no STATIC -> add it inline (static)
        indent = first[:len(first) - len(first.lstrip())]
        out[i] = indent + "STATIC " + st
        yield ("funclink.static", "\n".join(out), None)


# ---------------------------------------------------------------- line-neutrality (lane1 hard constraint)
_LINE_DIRECTIVE = re.compile(r"^\s*#line\s+(\d+)")
_LINE_SITE = re.compile(r"\b(ASSERT|ASSERT_EFI_ERROR|ASSERT_RETURN_ERROR|DEBUG)\s*\(")


def logical_line_sites(text):
    """[(logical_line, kind)] for each ASSERT/DEBUG/__LINE__-stamping site in `text`, honouring `#line`
    directives exactly as tools/linelogic.py does. The logical number is the value the compiler bakes
    into DebugAssert()'s __LINE__ immediate, so two function texts with the same list stamp identical
    __LINE__ bytes."""
    logical = 1
    out = []
    for line in text.split("\n"):
        md = _LINE_DIRECTIVE.match(line)
        if md:
            logical = int(md.group(1))
            continue
        hit = _LINE_SITE.search(line)
        if hit:
            out.append((logical, hit.group(1)))
        logical += 1
    return out


def line_neutral(orig, var):
    """True iff swapping `var` in for `orig` shifts NO baked __LINE__: same total line count (so nothing
    below the function in the file moves) AND every ASSERT/DEBUG site keeps its logical line number (so
    the function's own asserts are unchanged). lane1's hard search constraint."""
    if orig.count("\n") != var.count("\n"):
        return False
    return logical_line_sites(orig) == logical_line_sites(var)


def source_diff(orig_fn, var_fn, tag):
    """Unified diff of the function source: current -> variant (what a human applies, not the asm diff)."""
    import difflib
    return "\n".join(difflib.unified_diff(
        orig_fn.split("\n"), var_fn.split("\n"),
        fromfile="current", tofile=f"variant[{tag}]", lineterm=""))


# whole-text single mutators (yield (tag, text, None)); not composed into pairs
WHOLETEXT_RULES = {"ptypes": mut_ptypes, "initassign": mut_initassign, "loopform": mut_loopform,
                   "cachedptr": mut_cachedptr, "uncache": mut_uncache, "assertblock": mut_assertblock,
                   "moveassign": mut_moveassign, "splitvar": mut_splitvar, "castparam": mut_castparam,
                   "ternary": mut_ternary, "commute": mut_commute, "stmtswap": mut_stmtswap,
                   "debugargs": mut_debugargs,
                   "funclinkage": mut_funclinkage, "pointerwalk": mut_pointerwalk}


# ---------------------------------------------------------------- OPERATORS registry (beam driver API)
# tools/varbeam.py (the K-wide beam, lane5) imports this. Contract: each operator is a pure callable
#   op(fn: str) -> iterable[(label: str, variant_text: str)]
# where variant_text is the FULL mutated function text (ready to compile), behaviour-preserving. The
# driver composes op(parent_text) on each beam member, dedups by text, and gates each variant with
# line_neutral(ORIGINAL_base_fn, variant_text) (default on; --allow-line-shift to include the
# non-line-neutral ops below for imm-exact leads). label carries the operator's category prefix for
# provenance (type./commute./stmtswap./cond./ternary./rw.* ...).
#
# SAFE flag (lane1 guard; the driver reads getattr(op, "safe", True) and composes only SAFE ops by
# default, surfacing UNSAFE ones only under --unsafe and never returning an unsafe-chain hit as the
# answer). UNSAFE = can change behaviour, so only ever a LEAD: integer retype/cast that can truncate
# (a mask/address above bit 31), STATIC-on-a-LOCAL (persists across calls / re-entrancy), an inserted
# CpuPause/MemoryFence, moving a computation past code that could change its inputs (moveassign), a
# second copy made through a truncating cast (splitvar), and re-reading memory that an intervening call
# could have mutated (uncache). SAFE = behaviour-preserving refactors. NOTE: STATIC<->EXTERNAL on a
# whole FUNCTION is SAFE (same function, only emission/inlining) -- distinct from unsafe static-on-local;
# that operator is a TODO (needs the signature, not just the body).
def _op_from_sub(mut, safe=True):
    """Wrap a (tag, find, replace) substring generator as a full-text operator."""
    def op(fn):
        for tag, find, repl in mut(fn):
            if find in fn:
                t = fn.replace(find, repl, 1)
                if t != fn:
                    yield (tag, t)
    op.__name__ = mut.__name__
    op.safe = safe
    return op


def _op_from_whole(mut, safe=True):
    """Wrap a (tag, text, None) whole-text generator as a full-text operator."""
    def op(fn):
        for tag, text, _ in mut(fn):
            if text and text != fn:
                yield (tag, text)
    op.__name__ = mut.__name__
    op.safe = safe
    return op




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


# (ours) user-directed source-codegen-steering ops (lane5-validated, folded by lane3). See
# [[source-only-codegen-steering]]: steer regalloc/scheduling from source, not compiler flags.
_ASMPIN_KW = {"if", "while", "for", "return", "sizeof", "switch", "do", "else", "case"}


def _cand_vars(fn):
    """Locals that are assigned / incremented -- candidates whose allocation we may want to pin."""
    out = set(re.findall(r"\b([A-Za-z_]\w*)\s*(?:\+\+|--|\+=|-=|=[^=])", fn))
    return {c for c in out if c not in _ASMPIN_KW}


def mut_emptyasm_reg(fn):
    """(ours) Pin a local in a register via `__asm__ ("" : "+r" (VAR));` APPENDED same-line to a
    statement that mentions VAR (line-neutral; emits no instruction). Stops clang's LSR rewriting an
    induction var into a pointer, or regalloc from dropping a value. Validated byte-exact on Tcg2Pei
    BuildNonHostInfo (Reserved zero-fill index), G187 (lane5)."""
    lines = fn.split("\n")
    for var in sorted(_cand_vars(fn)):
        pin = ' __asm__ ("" : "+r" (%s));' % var
        for i, ln in enumerate(lines):
            s = ln.rstrip()
            if not s.endswith(";") or "__asm__" in s:
                continue
            if re.search(r"\b" + re.escape(var) + r"\b", s) is None:
                continue
            if s.count("(") != s.count(")") or s.count("[") != s.count("]"):
                continue  # balance guard
            yield ("asmpin.%s.L%d" % (var, i), "\n".join(lines[:i] + [s + pin] + lines[i + 1:]), None)


_REGPIN_CALLEE = ["rbx", "rbp", "r12", "r13", "r14", "r15"]
# Optional SEED from a known image reg-map (VARSEARCH_PINMAP="Var=reg,Var=reg,..."): when set, regpin /
# regpinp emit ONLY the mapped register for a mapped variable and skip unmapped ones, so the beam composes
# exactly the image's whole-function assignment instead of greedily discovering it (which can lock on a
# wrong first pick). Read the targets off rrdiff's reg-sub map / the image prologue.
_REGPIN_MAP = {}
for _kv in os.environ.get("VARSEARCH_PINMAP", "").split(","):
    if "=" in _kv:
        _k, _v = _kv.split("=", 1)
        _REGPIN_MAP[_k.strip()] = _v.strip()


def _regpin_regs(name):
    """Candidate registers for `name`: the single mapped reg if VARSEARCH_PINMAP set it, [] if a map is
    set but omits name (skip), else the full callee-saved set."""
    if _REGPIN_MAP:
        return [_REGPIN_MAP[name]] if name in _REGPIN_MAP else []
    return _REGPIN_CALLEE
_REGPIN_DECL = re.compile(
    r"^(?P<indent>\s+)(?P<type>[A-Za-z_]\w*)(?P<mid>\s+\**\s*|\s*\**\s+)(?P<name>[A-Za-z_]\w*)\s*;\s*$")
_REGPIN_SKIP = {"return", "if", "for", "while", "do", "switch", "else", "register", "STATIC", "CONST"}


def mut_regpin(fn):
    """(ours) Pin a decl-block local to a SPECIFIC callee-saved register:
    `register T x __asm__ ("rNN");` + `__asm__ ("" : "+r" (x));` appended same-line to x's first
    definition (placement is decisive -- lane2/lane6). One variant per (local, reg); the beam composes
    several to reproduce the image's whole-function register assignment (read the targets off rrdiff's
    reg-sub map). Skips address-taken locals (cannot take & of a register var) and already-register/pinned
    ones. Line-neutral (same-line additions). safe: behaviour-preserving."""
    lines = fn.split("\n")
    bl = fn[:fn.index("{")].count("\n")
    decls = []
    for i in range(bl + 1, len(lines)):
        s = lines[i]
        if not s.strip():
            if decls:
                break
            continue
        m = _REGPIN_DECL.match(s)
        if m and m.group("type") not in _REGPIN_SKIP:
            decls.append((i, m))
        else:
            break
    for i, m in decls:
        name = m.group("name")
        if re.search(r"&\s*" + re.escape(name) + r"\b(?!\s*(?:->|\.|\[))", fn):
            continue  # address of the variable itself taken -> cannot pin (member/elem address is fine)
        defj = next((j for j in range(i + 1, len(lines))
                     if re.search(r"(?<![=!<>])\b" + re.escape(name) + r"\s*=\s*[^=]", lines[j])), None)
        if defj is None or "__asm__" in lines[defj]:
            continue
        for reg in _regpin_regs(name):
            nl = list(lines)
            nl[i] = '%sregister %s%s%s __asm__ ("%s");' % (
                m.group("indent"), m.group("type"), m.group("mid"), name, reg)
            nl[defj] = lines[defj].rstrip() + ' __asm__ ("" : "+r" (%s));' % name
            yield ("regpin.%s.%s" % (name, reg), "\n".join(nl), None)


_REGPIN_PARAM = re.compile(
    r"^\s*(?:IN\s+OUT|IN|OUT)?\s*(?P<type>[A-Za-z_]\w*)(?P<mid>[\s\*]+)(?P<name>[A-Za-z_]\w*)\s*(?:OPTIONAL)?\s*$")


def _regpin_params(fn):
    """[(type, mid, name)] of the function's signature parameters (skips VOID)."""
    op = fn.index("(")
    depth = 0
    close = op
    for i in range(op, len(fn)):
        if fn[i] == "(":
            depth += 1
        elif fn[i] == ")":
            depth -= 1
            if depth == 0:
                close = i
                break
    out = []
    for part in fn[op + 1:close].split(","):
        part = part.strip()
        if not part or part.replace(" ", "") in ("VOID", "void"):
            continue
        m = _REGPIN_PARAM.match(part)
        if m:
            out.append((m.group("type"), m.group("mid"), m.group("name")))
    return out


_STRLIT = re.compile(r'"(?:\\.|[^"\\])*"' + r"|'(?:\\.|[^'\\])*'")


def _rename_ident_outside_strings(line, name, repl):
    """Rename whole-word `name` -> `repl` in a C source line, but NEVER inside a string or char literal
    (renaming a param inside a DEBUG format string corrupts the string bytes / printed output -- a
    behaviour change). Splits the line on string/char literals and substitutes only in the code spans."""
    pat = r"\b" + re.escape(name) + r"\b"
    out, last = [], 0
    for m in _STRLIT.finditer(line):
        out.append(re.sub(pat, repl, line[last:m.start()]))
        out.append(m.group(0))            # literal left untouched
        last = m.end()
    out.append(re.sub(pat, repl, line[last:]))
    return "".join(out)


def mut_regpin_param(fn):
    """(ours) Pin a PARAMETER to a specific callee-saved register via a register-copy local:
    `register T p_r __asm__ ("rNN") = p;` appended to the first decl line (line-neutral), with every
    body use of p renamed to p_r. The beam composes these with mut_regpin's local pins + cond reorders
    to reproduce a whole-function callee-saved assignment whose values are parameters. safe, behaviour-
    preserving (p_r starts = p and carries all uses). Refuses address-taken params (& of a register var
    is illegal)."""
    lines = fn.split("\n")
    bl = fn[:fn.index("{")].count("\n")           # line index of the opening '{'
    host = next((i for i in range(bl + 1, len(lines))
                 if lines[i].strip() and _REGPIN_DECL.match(lines[i])), None)
    if host is None:
        return
    for typ, mid, name in _regpin_params(fn):
        if re.search(r"&\s*" + re.escape(name) + r"\b(?!\s*(?:->|\.|\[))", fn):
            continue                              # address of the param itself taken -> cannot pin
        pr = name + "_r"
        for reg in _regpin_regs(name):
            body = [_rename_ident_outside_strings(ln, name, pr) if i > bl else ln
                    for i, ln in enumerate(lines)]
            body[host] = body[host].rstrip() + \
                ' register %s%s%s __asm__ ("%s") = %s; __asm__ ("" : "+r" (%s));' % (
                    typ, mid, pr, reg, name, pr)
            yield ("regpinp.%s.%s" % (name, reg), "\n".join(body), None)


# Line-neutral operators (safe for the default beam) and the non-line-neutral ones (reached only under
# --allow-line-shift; the driver's line_neutral(ORIGINAL_base_fn, variant) gate drops them otherwise).
# Each label carries a category prefix for provenance/weighting: type. ptype. castparam. declswap.
# static. unstatic. cond. assert. eqsucc. deadinit. commute. stmtswap. moveassign. uncache.
# assertcollapse. assertexpand. while. rw.<swap|unelse|elseify|invert> | split. combine. cacheptr.
# splitvar. ternary. dbgargs. loop.<cpupause|memoryfence>.
_FORHEAD = re.compile(r"\bfor\s*\(([^;{}]*);([^;{}]*);([^;{}()]*)\)")


def mut_ivorder(fn):
    """Reorder the comma-separated clauses of a for-loop's INIT and/or UPDATE (the induction updates),
    to flip the phi/IV REGISTRATION order the backend sees -- the ParseCsv latch-order lever (passdiff
    showed that residual is fixed from the first IR dump by the loop form). Behaviour-preserving when the
    clauses are independent, which the usual `i++, p++` / `i = 0, p = base` inductions are. Line-neutral
    (same line, reordered within it)."""
    for m in _FORHEAD.finditer(fn):
        init, cond, upd = m.group(1), m.group(2), m.group(3)
        for gi, clause in ((1, init), (3, upd)):
            parts = [p for p in clause.split(",")]
            stripped = [p.strip() for p in parts]
            if len([p for p in stripped if p]) < 2:
                continue
            for i in range(len(parts) - 1):
                if not stripped[i] or not stripped[i + 1]:
                    continue
                perm = parts[:]
                perm[i], perm[i + 1] = perm[i + 1], perm[i]
                newclause = ",".join(perm)
                groups = [init, cond, upd]
                groups[gi - 1] = newclause
                newfor = f"for ({groups[0]};{groups[1]};{groups[2]})"
                text = fn[:m.start()] + newfor + fn[m.end():]
                if text != fn:
                    yield (f"iv.{'init' if gi == 1 else 'upd'}.{m.start()}.{i}", text)


_IFELSE = re.compile(r"(?P<i>[ \t]*)if \((?P<c>.*?)\) \{(?P<a>.*?)\n(?P=i)\} else \{(?P<b>.*?)\n(?P=i)\}", re.S)


def mut_ifpolarity(fn):
    """Swap an if/else: `if (C) {A} else {B}` -> `if (!(C)) {B} else {A}`. Behaviour-preserving; flips
    the branch/condition polarity (and so the likely/fall-through arm the backend lays out first).
    Line-neutral only when the two arms have equal line counts (the beam's line_neutral gate drops the
    rest); useful for the density/branch-layout ties."""
    for m in _IFELSE.finditer(fn):
        c, a, b = m.group("c"), m.group("a"), m.group("b")
        if a.count("\n") != b.count("\n"):
            continue                      # keep line-neutral: only equal-height arms
        ind = m.group("i")
        newif = f"{ind}if (!({c})) {{{b}\n{ind}}} else {{{a}\n{ind}}}"
        text = fn[:m.start()] + newif + fn[m.end():]
        if text != fn:
            yield (f"ifpol.{m.start()}", text)


mut_ivorder.safe = True
mut_ifpolarity.safe = True
mut_earlyreturn.safe = True       # if/else <-> early-return/goto/invert: behaviour-preserving
LINE_NEUTRAL_OPS = [
    _op_from_sub(mut_types, safe=False), _op_from_sub(mut_declorder), _op_from_sub(mut_static, safe=False),
    _op_from_sub(mut_condorder), _op_from_sub(mut_assert), _op_from_sub(mut_eqsucc),
    _op_from_sub(mut_deadstore),
    _op_from_whole(mut_ptypes, safe=False), _op_from_whole(mut_loopform),
    _op_from_whole(mut_uncache, safe=False),
    _op_from_whole(mut_assertblock), _op_from_whole(mut_moveassign, safe=False),
    _op_from_whole(mut_castparam, safe=False),
    _op_from_whole(mut_commute), _op_from_whole(mut_stmtswap),
    _op_from_whole(mut_debugargs, safe=False),   # permutes DEBUG varargs -> CHANGES printed output; LEAD only
    _op_from_whole(mut_pointerwalk),
    _op_from_whole(mut_emptyasm_reg),   # (ours) asm register-pin; lane5-validated G187
    _op_from_whole(mut_regpin),         # (ours) explicit-register pin of a local; beam composes multi-pins
    _op_from_whole(mut_regpin_param),   # (ours) explicit-register pin of a PARAM (register-copy + rename)
    mut_ivorder,              # (ours) for-loop induction/latch-update order -> phi registration order
    mut_ifpolarity,           # (ours) if/else polarity swap -> branch-layout / fall-through order
    mut_earlyreturn,          # already yields (label, text)
    # mut_funclinkage is intentionally NOT in the beam: toggling the MEASURED function's own linkage
    # only changes its symbol/emission-ORDER (a full-build .text effect varbeam cannot see), not its
    # body bytes, and `static` removes the symbol so the function becomes unmeasurable. Its useful form
    # -- toggling a CALLEE's linkage to change whether it inlines into the measured function -- is a
    # whole-file op; run it via `varbeam --source-func <callee>` or by hand for the emission-order lever.
    # It stays in WHOLETEXT_RULES (singles/pairs driver + --source-func) but is kept out of OPERATORS.
]
LINE_SHIFTING_OPS = [
    _op_from_whole(mut_initassign), _op_from_whole(mut_cachedptr),
    _op_from_whole(mut_splitvar, safe=False),
    _op_from_whole(mut_ternary), _op_from_sub(mut_cpupause, safe=False),
]
# The beam driver (tools/varbeam.py) imports OPERATORS and gates every variant with line_neutral();
# the split above is advisory (which ops CAN shift lines), not a hard partition.
OPERATORS = LINE_NEUTRAL_OPS + LINE_SHIFTING_OPS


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


def _callgraph_range(mod, func, built_size):
    """Resolve a mis-paired function's real target range. Prefer fnbound's evidence-based MAIN output
    (the `t:0xSTART-0xEND <func> conf` row, which is reliable for functions with a __func__/string/GUID
    anchor); fall back to --callgraph's CONFIRMED entry (+ our size) for functions pinned only by a
    caller. Returns (start, end) or None."""
    import subprocess
    main = subprocess.run([sys.executable, "-I", os.path.join(HERE, "fnbound.py"), mod],
                          capture_output=True, text=True, cwd=V.ROOT)
    for line in main.stdout.splitlines():
        m = re.match(r"\s*t:0x([0-9a-f]+)-0x([0-9a-f]+)\s+" + re.escape(func) + r"\b", line)
        if m:
            return (int(m.group(1), 16), int(m.group(2), 16))
    cg = subprocess.run([sys.executable, "-I", os.path.join(HERE, "fnbound.py"), mod, "--callgraph", func],
                        capture_output=True, text=True, cwd=V.ROOT)
    m = re.search(r"CONFIRMED target address:\s*(0x[0-9a-f]+)", cg.stdout)
    if m:
        entry = int(m.group(1), 16)
        return (entry, entry + built_size)
    print(f"# fnbound could not resolve {func}'s range; pass --target-range manually", file=sys.stderr)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("module")
    ap.add_argument("function")
    ap.add_argument("--snap", default=V.SNAP)
    ap.add_argument("--target-range", default=None)
    ap.add_argument("--rules", default="types,ptypes,declorder,static,condorder,assert,eqsucc,"
                                       "earlyreturn,cpupause,initassign,loopform,cachedptr,uncache,"
                                       "assertblock,deadstore,moveassign,splitvar,castparam")
    ap.add_argument("--top", type=int, default=6, help="best singles to pair")
    ap.add_argument("--max-pairs", type=int, default=60)
    ap.add_argument("--singles-only", action="store_true")
    ap.add_argument("--no-cpupause", action="store_true")
    ap.add_argument("--source-func", default=None,
                    help="mutate THIS function's source but measure <function> (for a divergence that "
                         "lives in an inlined static callee with no symbol of its own)")
    args = ap.parse_args()
    rules = set(args.rules.split(","))
    tr = V.rng(args.target_range) if args.target_range else None

    # capture (via variants.load_ctx) and extract the function source
    meta = V.load_ctx(args.module, args.function, args.snap, tr, False)
    # auto target-range fallback: if fnbyname's estimate is shorter than half our function, the
    # function is mis-paired; ask fnbound --callgraph (lane4's locator) for the real entry.
    if tr is None and meta.get("target_range") and meta.get("built_size"):
        ts, te = meta["target_range"]
        span, bsz = te - ts, meta["built_size"]
        if span * 3 < bsz * 2 or span * 2 > bsz * 3:   # estimate off by >1.5x either way = mis-paired
            tr = _callgraph_range(args.module, args.function, bsz)
            if tr:
                print(f"# target-range auto-fallback: fnbyname estimate {span:#x} vs our {bsz:#x} "
                      f"(>1.5x off); fnbound -> {tr[0]:#x}-{tr[1]:#x}")
                meta = V.load_ctx(args.module, args.function, args.snap, tr, True)
    cdir = V.ctx_dir(args.module, args.function)
    base = open(os.path.join(cdir, "source.c"), newline="").read().replace("\r\n", "\n")
    sfunc = args.source_func or args.function
    s, e = V.function_span(base, sfunc)
    fn = base[s:e]

    def materialize(text):
        # when mutating an inlined callee, emit a whole-file variant (base with the callee's span
        # replaced) so variants.run compiles the file and still measures <function>'s bytes.
        return (base[:s] + text + base[e:]) if sfunc != args.function else text

    singles, subs = gen_singles(fn, rules, not args.no_cpupause)
    singles = {t: materialize(v) for t, v in singles.items()}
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
    if best and not best["bytes"] and best["tag"].startswith(("type.", "ptype.", "loop.", "cacheptr.")):
        print("#   NOTE: a NON-bytes-exact 'improvement' is a HYPOTHESIS to verify against the image, "
              "not a fix. A type narrowing can be semantically wrong (truncating an address/encryption "
              "mask); an inserted CpuPause/MemoryFence or a cache often just perturbs register "
              "allocation and lowers d-ins by coincidence (verified real on PvUefiGetVariable, FALSE on "
              "CoreLoadPeImage's pause: the image had no `pause` and the same call count). Only a "
              "bytes-exact hit is self-justifying; otherwise confirm the image actually has that "
              "instruction/type at that site before acting.")
    hit = next((r for r in rows if r["bytes"]), None)
    if hit:
        print(f"\n*** BYTES-EXACT HIT (single): {hit['tag']} ***")
        print("    verify with a full build + all-consumer exact-set check before committing.")
        return 0
    if args.singles_only:
        return 0

    # pairs of the best composable singles
    top = [r["tag"] for r in rows if r["tag"] in subs][:args.top]
    combos = list(itertools.combinations(top, 2))
    # cross-category: dead-store removal x declaration order, included even when each is individually
    # neutral (lane4: decl order only took effect once the dead initialiser was removed).
    ds = [t for t in subs if t.startswith("deadinit.")]
    do = [t for t in subs if t.startswith("declswap.")]
    for a in ds:
        for b in do:
            if (a, b) not in combos and (b, a) not in combos:
                combos.append((a, b))
    pairs = {}
    for a, b in combos:
        text = apply_sub(fn, [subs[a], subs[b]])
        if text and text != fn:
            pairs[f"{a}__{b}"] = materialize(text)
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
