#!/usr/bin/env python3
"""Compare the NUL-terminated string pools of a built module against the target module.

usage: strdiff.py <target.fd> <outdir> [--all | Module ...] [--compare FILE]

LLD content-sorts the merged read-only string pool (SHF_MERGE|STRINGS .rodata.str1.1 ASCII and
.rodata.str2.2 UTF-16), appended to .text for these PEIMs/DXE drivers (they have no .rdata). A
single changed string -- a stray trailing space, a missing '\\n' -- resorts the whole pool and
shifts every later byte, so byte-level ndiff is huge but the *set* of string pieces differs by
just that one piece. This lists the pieces present on only one side, and pairs near-misses
(Levenshtein <= 2, e.g. a trailing space/newline) so "same string, +1 char = the mover" is
obvious. ASCII and UTF-16 pools are compared separately (a wide mover sorts in its own pool).

No normalization: \\n \\r \\t and spaces are preserved exactly (a stray space IS the bug); only
the trailing NUL terminator is stripped. Needs no disassembly -- pure byte extraction.

Per differing piece prints: module, side (built/target), pool (ascii/utf16), the escaped string,
its near-pair partner on the other side if any, and -- for built-side pieces -- the map
symbol/object the string's offset resolves to, when it is not in the anonymous merged pool.
"""
import argparse
import glob
import importlib.util
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compare = _load("compare")

ASCII = re.compile(rb"[ -~\n\r\t]{4,}\x00")           # printable ASCII run (lane3's {4,}) + NUL
MAPSYM = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+([A-Za-z_]\w*)\s*$")


def sections(pe):
    """[(name, va, data)] for a PE32+/TE image's sections."""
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
        out.append((name.rstrip(b"\0").decode(errors="replace"), va, pe[ro:ro + rs]))
    return out


def ascii_pieces(data, base):
    """(start_rva, string, end_rva) for each ASCII run; end is one past the NUL terminator."""
    return [(base + m.start(), m.group()[:-1].decode("latin1"), base + m.end()) for m in ASCII.finditer(data)]


def utf16_pieces(data, base, minlen=4):
    """Runs of (printable-ASCII, 0x00) wide chars ending in 0x0000. The 0x00 high byte is the
    structural test that tells a real CHAR16 string from code bytes that happen to look printable."""
    out = []
    n = len(data)
    i = 0
    while i + 1 < n:
        j = i
        chars = []
        while j + 1 < n and not (data[j] == 0 and data[j + 1] == 0):
            lo, hi = data[j], data[j + 1]
            if hi != 0 or not (0x20 <= lo <= 0x7E or lo in (9, 10, 13)):
                chars = None
                break
            chars.append(chr(lo))
            j += 2
        if chars is not None and len(chars) >= minlen and j + 1 < n and data[j] == 0 and data[j + 1] == 0:
            out.append((i + base, "".join(chars), j + 2 + base))
            i = j + 2
        else:
            i += 1
    return out


def packed(pieces):
    """Keep only pieces that sit immediately next to another piece. The merged string pool packs
    strings back-to-back (end of one == start of the next); isolated 4+ char printable runs in the
    middle of .text code (e.g. an x86 `cmp [rip+disp]` whose bytes read 'H;5'M') are dropped."""
    keep = []
    for i, (st, s, en) in enumerate(pieces):
        prev_adj = i > 0 and pieces[i - 1][2] == st
        next_adj = i + 1 < len(pieces) and en == pieces[i + 1][0]
        if prev_adj or next_adj:
            keep.append((st, s))
    return keep


def pools(pe):
    """({ascii string: rva}, {utf16 string: rva}) over all sections but .reloc."""
    a, u = {}, {}
    for name, va, data in sections(pe):
        if name == ".reloc":
            continue
        for off, s in packed(ascii_pieces(data, va)):
            a.setdefault(s, off)
        for off, s in packed(utf16_pieces(data, va)):
            u.setdefault(s, off)
    return a, u


def map_resolve(mapfile):
    """Sorted [(vma, size, name)] of bare named symbols. The merged string pool is anonymous
    (<internal>:(.rodata.str1.1/str2.2)), so most string offsets won't resolve -- that's fine, the
    string content is what lane3 greps for; a name is only emitted when the offset is truly in one."""
    syms = []
    if not mapfile or not os.path.exists(mapfile):
        return syms
    for line in open(mapfile):
        m = MAPSYM.match(line)
        if m and int(m[2], 16):
            syms.append((int(m[1], 16), int(m[2], 16), m[3]))
    syms.sort()
    return syms


def at(ranges, rva):
    import bisect
    i = bisect.bisect_right(ranges, (rva, 1 << 62)) - 1
    if 0 <= i < len(ranges):
        v, sz, name = ranges[i]
        if v <= rva < v + sz:
            return name
    return None


def lev(a, b, cap=3):
    """Levenshtein distance, early-out once it exceeds cap-1 (returns >= cap)."""
    if abs(len(a) - len(b)) >= cap:
        return cap
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            best = min(best, cur[-1])
        if best >= cap:
            return cap
        prev = cur
    return prev[-1]


def esc(s):
    return s.encode("unicode_escape").decode("ascii")


def map_for(outdir, name):
    p = os.path.join(outdir, name + ".map")
    if os.path.exists(p):
        return p
    hits = glob.glob(os.path.join(outdir, "**", name + ".map"), recursive=True)
    return hits[0] if hits else None


def diff_module(key, tgt_pe, built_pe, mapfile):
    """[(side, pool, string, partner_or_None, built_symbol_or_None)] sorted, [] if pools agree."""
    tA, tU = pools(tgt_pe)
    bA, bU = pools(built_pe)
    syms = map_resolve(mapfile)
    rows = []
    for pool, bset, tset in (("ascii", bA, tA), ("utf16", bU, tU)):
        ob = sorted(set(bset) - set(tset))
        ot = sorted(set(tset) - set(bset))
        # near-pair each built-only piece with its closest target-only piece (Levenshtein <= 2)
        pair = {}
        used = set()
        for s in ob:
            best, bd = None, 3
            for t in ot:
                if t in used:
                    continue
                d = lev(s, t)
                if d < bd:
                    best, bd = t, d
            if best is not None:
                pair[("B", s)] = best
                pair[("T", best)] = s
                used.add(best)
        for s in ob:
            rows.append(("built", pool, s, pair.get(("B", s)), at(syms, bset[s])))
        for s in ot:
            rows.append(("target", pool, s, pair.get(("T", s)), None))
    return rows


def main():
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("fd")
    ap.add_argument("outdir")
    ap.add_argument("mods", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--compare", default=None)
    a = ap.parse_args()

    copies = {}
    for g, n, pe in compare.mods_with_guid(a.fd):
        copies.setdefault(n, []).append((g, pe))

    if a.all or not a.mods:
        cmp_txt = a.compare or os.path.join(a.outdir, "compare.txt")
        want = []
        if os.path.exists(cmp_txt):
            for line in open(cmp_txt):
                p = line.split()
                if len(p) >= 2 and p[1] == "DIFF":
                    want.append(p[0])
        else:  # no compare.txt: every module whose built bytes differ from the target
            for n, cs in copies.items():
                if len(cs) == 1 and os.path.exists(os.path.join(a.outdir, n + ".efi")):
                    if open(os.path.join(a.outdir, n + ".efi"), "rb").read() != cs[0][1]:
                        want.append(n)
    else:
        want = a.mods

    total = 0
    for key in want:
        name = key.split("@")[0]
        cs = copies.get(name, [])
        if not cs:
            continue
        if "@" in key:
            g8 = key.split("@")[1]
            tgt = next((pe for g, pe in cs if g.startswith(g8)), None)
            bp = compare.built_path(a.outdir, name, next(g for g, _ in cs if g.startswith(g8)))
        else:
            tgt = cs[0][1]
            bp = os.path.join(a.outdir, name + ".efi")
        if tgt is None or not bp or not os.path.exists(bp):
            continue
        rows = diff_module(key, tgt, open(bp, "rb").read(), map_for(a.outdir, name))
        total += len(rows)
        if not rows:
            continue
        print(f"\n### {key}: {len(rows)} differing string piece(s)")
        for side, pool, s, partner, sym in rows:
            line = f"  {side:6} {pool:5} \"{esc(s)}\""
            if partner is not None:
                line += f"  ~ \"{esc(partner)}\""
            if side == "built" and sym:
                line += f"  @ {sym}"
            print(line)
    print(f"\n# {total} differing string pieces across {len(want)} module(s)")


if __name__ == "__main__":
    main()
