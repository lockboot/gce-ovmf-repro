#!/usr/bin/env python3
"""Exact-image check for the baseline build.

usage: hashcheck.py <target.fd> <built.fd> [blob-report.txt]

Prints IDENTICAL with the SHA-256 and the number of modules still assembled from the target's
sections (from the blob report), or MISMATCH with the FFS files that differ, and exits non-zero.
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ffscompare  # noqa: E402


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    t, b = open(sys.argv[1], "rb").read(), open(sys.argv[2], "rb").read()
    th, bh = hashlib.sha256(t).hexdigest(), hashlib.sha256(b).hexdigest()
    blobs = None
    if len(sys.argv) == 4:
        rep = [l for l in open(sys.argv[3]) if l.strip() and not l.startswith("#")]
        blobs = len(rep)
        # Guard: generated tables (PCD database, VFR/UNI offsets, compiled ASL) must stay reproduced
        # from source. A module borrowing one of these from the target re-adds a pcddb/vfruni/aml tag
        # to its report line. Warn loudly so a regression in those does not hide inside the module set.
        gen = [l.split()[0] for l in rep
               if any(t in l[l.rfind("["):] for t in ("pcddb", "vfruni", "aml"))]
        if gen:
            print(f"BASELINE: WARNING: {len(gen)} module(s) now borrow a generated table "
                  f"(pcddb/vfruni/aml) from the target: {', '.join(sorted(set(gen)))}", file=sys.stderr)
    if th == bh:
        extra = f"; {blobs} modules still from the target's sections" if blobs is not None else ""
        print(f"BASELINE: IDENTICAL to {sys.argv[1]} (sha256 {bh}){extra}")
        return
    print(f"BASELINE: MISMATCH (target {th}, built {bh})")
    a, c = ffscompare.fvs(t, {}), ffscompare.fvs(b, {})
    for key in a:
        if c.get(key) != a[key]:
            print(f"  differs: {ffscompare.ui(a[key]) or key[1]}")
    sys.exit(1)


if __name__ == "__main__":
    main()
