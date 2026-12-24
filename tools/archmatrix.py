#!/usr/bin/env python3
"""B110 release archaeology: classify the 7 DIFF modules across every GCE OVMF release vs a
reference .fd (the target by default), using reldiff.py.

usage: archmatrix.py <releases_dir> <timeline.txt> <ref.fd> <workdir> [--mods M ...]

For each release listed in timeline.txt (chronological), runs reldiff(release.fd, ref.fd) over the
chosen modules and records, per module, one of:
  ident   module bytes identical to ref (not in reldiff's diff list)
  code    masked code multiset differs
  layout  code identical, order differs
  line    only ASSERT __LINE__ moved (and nothing else)
  str     only string-pool differs
  missing module absent from this release
Combinations collapse to the strongest (code > layout > str > line). Prints a module x release
matrix (releases as rows, chronological) plus a per-module change-boundary summary.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODS = ["BdsDxe", "PvUefiRuntimeDxe", "QemuFwCfgAcpiPlatform", "SecurityStubDxe",
        "Tcg2Dxe", "Tcg2Pei", "TdxDxe"]

ROW = re.compile(r"^(\S+)\s+\d+\s+\d+\s+(.)\s+(.)\s+(.)\s+(.)\s*$")


def classify(reldiff_out, mods):
    """{module: tag} from one reldiff stdout. Modules not in the table are 'ident'."""
    seen = {}
    for ln in reldiff_out.splitlines():
        m = ROW.match(ln.rstrip())
        if not m:
            continue
        name, line, strs, code, layout = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        if name == "module":
            continue
        y = lambda c: c.strip() == "Y"
        if y(code):
            tag = "code"
        elif y(layout):
            tag = "layout"
        elif y(strs):
            tag = "str"
        elif y(line):
            tag = "line"
        else:
            tag = "ident"
        seen[name] = tag
    return {m: seen.get(m, "ident") for m in mods}


def main():
    import argparse
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("releases_dir")
    ap.add_argument("timeline")
    ap.add_argument("ref")
    ap.add_argument("workdir")
    ap.add_argument("--mods", nargs="*", default=MODS)
    args = ap.parse_args()

    # full 96-hex hashes available on disk, keyed by their 16-char prefix
    full = {}
    for fn in os.listdir(args.releases_dir):
        m = re.fullmatch(r"([0-9a-f]{96})\.fd", fn)
        if m:
            full[m.group(1)[:16]] = m.group(1)

    rels = []  # (date, cl, feat, shorthash, fullhash)
    for ln in open(args.timeline):
        p = ln.split()
        if len(p) >= 4 and re.fullmatch(r"[0-9a-f]{16}", p[3]):
            fh = full.get(p[3])
            if fh:
                rels.append((p[0], p[1], p[2], p[3], fh))
            else:
                sys.stderr.write(f"NO fd for short {p[3]}\n")

    results = []  # (date, cl, hash, {module: tag})
    for i, (date, cl, feat, sh, h) in enumerate(rels):
        fd = os.path.join(args.releases_dir, h + ".fd")
        if not os.path.exists(fd):
            sys.stderr.write(f"MISSING fd {h}\n")
            continue
        wd = os.path.join(args.workdir, h[:12])
        os.makedirs(wd, exist_ok=True)
        r = subprocess.run([sys.executable, os.path.join(HERE, "reldiff.py"),
                            fd, args.ref, wd] + list(args.mods),
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.stderr.write(f"reldiff FAIL {h}: {r.stderr[-400:]}\n")
            continue
        tags = classify(r.stdout, args.mods)
        results.append((date, cl, h, tags))
        sys.stderr.write(f"[{i+1}/{len(rels)}] {date} {h[:12]} "
                         + " ".join(f"{m}:{t}" for m, t in tags.items()) + "\n")

    # matrix
    SY = {"ident": ".", "code": "C", "layout": "L", "str": "S", "line": "n", "missing": "x"}
    w = max(len(m) for m in args.mods)
    hdr = "  ".join(m[:6].rjust(6) for m in args.mods)
    print(f"{'date':10} {'cl':>11} {'hash':12}  " + hdr)
    for date, cl, h, tags in results:
        row = "  ".join(SY[tags[m]].center(6) for m in args.mods)
        print(f"{date:10} {cl:>11} {h[:12]}  " + row)
    print("\nlegend: . ident  C code  L layout  S str  n line  x missing")

    # per-module boundaries
    print("\n== change boundaries (consecutive releases where the tag flips) ==")
    for m in args.mods:
        seq = [(date, cl, tags[m]) for date, cl, h, tags in results]
        print(f"\n{m}:")
        prev = None
        for date, cl, t in seq:
            if t != prev:
                print(f"  {date} cl={cl:>11}  -> {t}")
                prev = t


if __name__ == "__main__":
    main()
