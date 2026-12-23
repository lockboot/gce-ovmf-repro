#!/usr/bin/env python3
"""README progress bars: byte-identical vs functionally equivalent vs remaining.

usage: progress.py <compare output file> [--write README.md]

Counts every module FFS in the target image (CpuMpPei/CpuDxe have two copies each). Byte-identical
(IDENTICAL or REBASED) comes from `make compare` output; every other module must have a line in
notes/module-status.txt saying functional / remaining / parked. Prints the progress block; with --write,
replaces the text between the <!-- progress:begin --> and <!-- progress:end --> markers in the README.
Fails if a non-identical module has no status line, or a listed module is identical (keep the file honest).
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DUPS = {"CpuMpPei": ["280251C4", "EDADEB9D"], "CpuDxe": ["6490F1C5", "1A1E4886"]}
W = 40


def bar(parts):
    total = sum(n for n, _ in parts)
    out, acc, used = "", 0, 0
    for n, ch in parts:
        acc += n
        end = round(acc * W / total)
        out += ch * (end - used)
        used = end
    return out


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    status = {}
    for line in open(os.path.join(ROOT, "notes", "module-status.txt")):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, cat, *_ = line.split(None, 2)
        status[name] = cat
    ident, other = set(), set()
    for line in open(sys.argv[1]):
        p = line.split()
        if len(p) >= 2 and p[1] in ("IDENTICAL", "REBASED"):
            ident.add(p[0])
        elif len(p) >= 2 and p[1] in ("DIFF", "NOT"):
            other.add(p[0])
    names = sorted(ident | other) + [d for d in (f"{m}@{g}" for m, gs in DUPS.items() for g in gs) if d not in ident | other]
    listed = {"remaining": [], "parked": []}
    counts = {"identical": 0, "functional": 0, "remaining": 0, "parked": 0}
    problems = []
    for n in names:
        if n in ident:
            counts["identical"] += 1
            if n in status:
                problems.append(f"{n} is identical but listed in module-status.txt")
        elif n in status:
            counts[status[n]] += 1
            if status[n] in listed:
                listed[status[n]].append(n.split("@")[0] if n.split("@")[0] not in DUPS else n.replace("@", " ") )
        else:
            problems.append(f"{n} has no status line")
    if problems:
        sys.exit("\n".join(problems))
    total = sum(counts.values())
    pct = {k: round(100 * v / total) for k, v in counts.items()}
    rem = counts["remaining"] + counts["parked"]
    block = (
        "```\n"
        f"{bar([(counts['identical'], '█'), (counts['functional'], '▓'), (rem, '░')])}\n"
        f"█ byte-identical rebuild      {counts['identical']:3} / {total}  ({pct['identical']}%)\n"
        f"▓ functionally equivalent     {counts['functional']:3} / {total}  ({pct['functional']}%)\n"
        f"░ remaining                   {rem:3} / {total}  ({pct['remaining'] + pct['parked']}%)"
        f"   of which parked SEV-SNP/SVSM: {counts['parked']}\n"
        "```\n\n"
        f"Remaining, in progress: {', '.join(listed['remaining'])}.  \n"
        f"Parked (SEV-SNP/SVSM code, inert under TDX, Google's bytes kept): {', '.join(listed['parked'])}.  \n"
        "Per-module status and reasons: `notes/module-status.txt`; regenerate with `tools/progress.py`.\n"
    )
    print(block, end="")
    if "--write" in sys.argv:
        path = sys.argv[sys.argv.index("--write") + 1]
        s = open(path).read()
        new = re.sub(r"(<!-- progress:begin -->\n).*?(<!-- progress:end -->)", lambda m: m.group(1) + block + m.group(2),
                     s, flags=re.S)
        if new == s and "<!-- progress:begin -->" not in s:
            sys.exit("README has no progress markers")
        open(path, "w").write(new)


if __name__ == "__main__":
    main()
