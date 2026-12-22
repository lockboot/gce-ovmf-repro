#!/usr/bin/env python3
"""Name the target's extra dynamic PCDs: align its PCD databases with ours and list candidates.

usage: pcdslots.py <target.fd> <our OVMF.fd> <our Build/.../X64 dir> <edk2 dir> [<extra .dec>...]

edk2 numbers dynamic PCDs in the order of "<TokenSpaceGuidCName>.<TokenCName>" (PlatformAutoGen
SortDynamicPcd: a plain sort on the full name), DynamicEx tokens last. The image carries no names,
but our build does (tools/pcddb.py names them from AutoGen.h). So our named tokens are a
subsequence of the target's: align by type (datum + PCD type), then every unmatched target token
sits between two named neighbours, and its name must sort between theirs. Candidates are the
PCDs declared in some .dec as dynamic-capable, of the right datum type, in that name range; a '*'
marks a DEC default equal to the target's value (uninitialised = 0). An extra token next to a run of
same-typed tokens can sit anywhere in that run, so its name bracket is widened across the run.
Extra .dec files (e.g. from current upstream) add candidates for PCDs this tree does not declare.
Also reports matched tokens whose default differs (DSC default changes).
"""
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pcddb  # noqa: E402

DATUM = {"BOOLEAN": "BOOL", "UINT8": "U8", "UINT16": "U16", "UINT32": "U32", "UINT64": "U64", "VOID*": "PTR"}


SKIP = ("ArmPkg", "ArmVirtPkg", "ArmPlatformPkg", "EmbeddedPkg")  # not in the OVMF X64 build


def dec_pcds(edk2, extra=()):
    """{TokenCName: [(space, datum, default, dynamic_ok, dec)]} from every .dec in the tree."""
    out = {}
    files = [d for d in glob.glob(os.path.join(edk2, "*Pkg", "*.dec")) if not d.split(os.sep)[-2] in SKIP]
    for dec in files + list(extra):
        section = ""
        for line in open(dec, errors="replace"):
            line = line.split("#", 1)[0].strip()
            if line.startswith("["):
                section = line
                continue
            m = re.match(r"(\w+)\.(\w+)\s*\|\s*([^|]*)\|\s*(\w+\*?)\s*\|", line)
            if m and "Pcds" in section:
                space, name, default, datum = m[1], m[2], m[3].strip(), m[4]
                e = (space, DATUM.get(datum, datum), default, "Dynamic" in section)
                if e not in out.setdefault(name, []):
                    out[name].append(e)
    return out


def as_int(s):
    s = s.strip()
    if s in ("TRUE", "FALSE"):
        return int(s == "TRUE")
    try:
        return int(s, 0)
    except ValueError:
        return None


def key(t):
    return (t["type"], t["datum"])


def align(tgt, ours):
    """Longest type-compatible subsequence alignment; prefer equal values on ties."""
    n, m = len(tgt), len(ours)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            s = max(best[i + 1][j], best[i][j + 1])
            if key(tgt[i]) == key(ours[j]):
                s = max(s, best[i + 1][j + 1] + 2 + (tgt[i].get("value") == ours[j].get("value")))
            best[i][j] = s
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if key(tgt[i]) == key(ours[j]) and \
                best[i][j] == best[i + 1][j + 1] + 2 + (tgt[i].get("value") == ours[j].get("value")):
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def main():
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    tgt_fd, our_fd, x64, edk2 = sys.argv[1:5]
    decs = dec_pcds(edk2, sys.argv[5:])
    named = pcddb.names(x64)
    tdbs = [pcddb.decode(d) for d in pcddb.databases(tgt_fd)]
    odbs = [pcddb.decode(d) for d in pcddb.databases(our_fd)]
    obase = 0
    for phase, (td, od) in enumerate(zip(tdbs, odbs)):
        tex = {e[1] for e in td["ex"]}
        oex = {e[1] for e in od["ex"]}
        tt = [t for t in td["tokens"] if t["idx"] + 1 not in tex]
        ot = [t for t in od["tokens"] if t["idx"] + 1 not in oex]

        def full(t):
            nm = sorted(named.get(obase + t["idx"] + 1, []))
            if not nm:
                return None
            space = decs.get(nm[0], [("?",)])[0][0]
            return f"{space}.{nm[0]}"

        pairs = align(tt, ot)
        print(f"# {'PEI' if phase == 0 else 'DXE'}: target {len(tt)} tokens, ours {len(ot)}, matched {len(pairs)}")
        for (i, j) in pairs:
            a, b = tt[i].get("value"), ot[j].get("value")
            if a != b:
                print(f"  default differs: {full(ot[j])}: target {a if isinstance(a, str) else hex(a)}, ours {b if isinstance(b, str) else hex(b)}")
        matched = {i: j for i, j in pairs}
        for i, t in enumerate(tt):
            if i in matched:
                continue
            # Nearest matched neighbours, widened across runs of the same type (ambiguous slots).
            a = i - 1
            while a >= 0 and (a not in matched or key(tt[a]) == key(t)):
                a -= 1
            b = i + 1
            while b < len(tt) and (b not in matched or key(tt[b]) == key(t)):
                b += 1
            lo = full(ot[matched[a]]) if a >= 0 else None
            hi = full(ot[matched[b]]) if b < len(tt) else None
            if True:
                val = t.get("value", "")
                want = 0 if val == "uninit" else val if isinstance(val, int) else None
                cands = []
                for name, entries in decs.items():
                    for space, datum, default, dyn in entries:
                        f = f"{space}.{name}"
                        if not dyn or datum != t["datum"]:
                            continue
                        if (lo and f <= lo) or (hi and f >= hi):
                            continue
                        mark = "*" if want is not None and as_int(default) == want else " "
                        cands.append(f"{mark}{f}={default}")
                print(f"  extra: {t['type']} {t['datum']} value={val if not isinstance(val, int) else hex(val)}"
                      f"  between {lo} .. {hi}")
                for c in sorted(cands, key=lambda c: c[0] != "*")[:12]:
                    print(f"      {c}")
        obase += len(od["tokens"])


if __name__ == "__main__":
    main()
