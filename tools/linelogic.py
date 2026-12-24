#!/usr/bin/env python3
"""linelogic.py -- compute the logical (__LINE__) value of every physical line
in a C file, honouring `#line N` directives, and report each ASSERT/DEBUG line
with its physical and logical line number.

Usage: linelogic.py FILE [FILE ...]

The logical number is what the compiler stamps into DebugAssert()'s __LINE__
immediate, i.e. what must equal the image's line number for byte-exactness.
A `#line N` on physical line P sets the NEXT physical line (P+1) to logical N.
"""
import re
import sys

LINE_RE = re.compile(r'^\s*#line\s+(\d+)')
HIT_RE = re.compile(r'\b(ASSERT|ASSERT_EFI_ERROR|ASSERT_RETURN_ERROR|DEBUG)\s*\(')


def analyze(path):
    with open(path, 'rb') as f:
        raw = f.read()
    # keep CRLF awareness but split on \n
    text = raw.decode('utf-8', 'replace')
    lines = text.split('\n')
    logical = 1
    rows = []          # (phys, logical, kind, stripped)
    directives = []    # (phys, target, delta_vs_natural)
    for i, line in enumerate(lines, start=1):
        m = LINE_RE.match(line)
        if m:
            target = int(m.group(1))
            # natural logical that the NEXT line would have had
            natural_next = logical + 1
            directives.append((i, target, target - natural_next))
            logical = target - 1  # next physical line becomes `target`
            logical += 1
            continue
        hit = HIT_RE.search(line)
        if hit:
            rows.append((i, logical, hit.group(1), line.strip()[:70]))
        logical += 1
    return directives, rows


def main():
    for path in sys.argv[1:]:
        directives, rows = analyze(path)
        print(f"\n=== {path} ===")
        print("-- directives (phys -> target; delta vs natural: + pads up, - pulls back) --")
        for phys, target, delta in directives:
            sign = '+' if delta >= 0 else ''
            print(f"  phys {phys:5d}  #line {target:<6d}  ({sign}{delta})")
        print("-- assert/debug sites (phys / logical=image __LINE__) --")
        for phys, logical, kind, s in rows:
            flag = '  <<< ' if phys != logical else '      '
            print(f"  phys {phys:5d}  img {logical:5d}{flag}{kind}: {s}")


if __name__ == '__main__':
    main()
