#!/usr/bin/env python3
"""Which upstream revision of a source file the target was built from, by its ASSERT lines.

usage: fileversion.py <edk2 dir> <source path> <rev range> <target.efi> <target.s>...

Takes the target's ASSERT sites for the file's basename (tools/assertlines.py: file, line,
description) from one or more target modules, then for every revision of <source path> in
<rev range> (e.g. edk2-stable202302..origin/master, plus the range's start) checks how many of
those sites sit on an ASSERT line of that revision: the line must contain ASSERT and, for a
plain ASSERT, the description's text must start there (whitespace-insensitive). Prints revisions
best first. A revision that matches every site is the file Google built (or one with identical
line layout); partial scores show which edits are present. Also prints, per revision, how many
sites' descriptions occur anywhere in the file and how many runs of distinct line shifts they need
(for GCE-patched files, where exact lines move).
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assertlines import sites  # noqa: E402

ERR = "!(((INTN)(RETURN_STATUS)("


def norm(s):
    return re.sub(r"\s+", "", s)


def score(text, want):
    lines = text.split("\n")
    hit = 0
    for line, desc in want:
        if not 0 < line <= len(lines):
            continue
        src = lines[line - 1]
        if "ASSERT" not in src:
            continue
        if desc.startswith(ERR):
            hit += "ERROR" in src
            continue
        tail = norm(" ".join(lines[line - 1:line + 6]))
        m = re.search(r"ASSERT\s*\(", " ".join(lines[line - 1:line + 6]))
        if m and norm(" ".join(lines[line - 1:line + 6])[m.end():]).startswith(norm(desc)[:40]):
            hit += 1
        elif norm(desc)[:40] in tail:
            hit += 1
    return hit


def shifts(text, want):
    """(sites whose description occurs in the file, distinct line shifts needed): edits that move
    lines (a patched file) keep the first number high and raise the second only a little."""
    lines = text.split("\n")
    found, deltas = 0, []
    for line, desc in want:
        key = norm(desc)[:40]
        cands = [i + 1 for i, l in enumerate(lines) if "ASSERT" in l and
                 (key in norm(" ".join(lines[i:i + 6])) or (desc.startswith(ERR) and "ERROR" in l))]
        if cands:
            found += 1
            deltas.append(min((line - c for c in cands), key=abs))
    runs = sum(1 for i, d in enumerate(deltas) if i == 0 or d != deltas[i - 1])
    return found, runs


def main():
    if len(sys.argv) < 6 or len(sys.argv) % 2:
        sys.exit(__doc__)
    edk2, path, rng = sys.argv[1:4]
    base = os.path.basename(path)
    want = set()
    for efi, asm in zip(sys.argv[4::2], sys.argv[5::2]):
        want |= {(l, d) for f, l, d in sites(efi, asm) if f == base}
    want = sorted(want)
    if not want:
        sys.exit(f"no ASSERT sites for {base} in the target modules")
    git = ["git", "-C", edk2]
    revs = subprocess.run(git + ["log", "--format=%h %ad %s", "--date=short", rng, "--", path],
                          capture_output=True, text=True).stdout.splitlines()
    start = rng.split("..")[0]
    revs.append(subprocess.run(git + ["log", "-1", "--format=%h %ad %s", "--date=short", start],
                               capture_output=True, text=True).stdout.strip() + "  (range start)")
    rows = []
    for r in revs:
        h = r.split()[0]
        text = subprocess.run(git + ["show", f"{h}:{path}"], capture_output=True, text=True).stdout
        if text:
            t = text.replace("\r", "")
            found, runs = shifts(t, want)
            rows.append((score(t, want), found, runs, r))
    print(f"# {len(want)} ASSERT sites for {base}; columns: exact-line, present, shift-runs")
    for s, f, n, r in sorted(rows, key=lambda x: (-x[0], -x[1], x[2]))[:15]:
        print(f"{s:4} {f:4} {n:4}  {r[:96]}")


if __name__ == "__main__":
    main()
