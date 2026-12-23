#!/usr/bin/env python3
"""Rank shapediff.py blocks by size. usage: shaperank.py <shapediff output> [N]"""
import re, sys
r = []
for l in open(sys.argv[1]):
    m = re.search(r'^---- (\w+) t\[(\d+):(\d+)\] b\[(\d+):(\d+)\]', l)
    if m:
        t = int(m[3]) - int(m[2]); b = int(m[5]) - int(m[4])
        r.append((max(t, b), t, b, l.strip()))
n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
for x in sorted(r, reverse=True)[:n]:
    print(x[1], x[2], x[3])
print('blocks', len(r), 'sum t', sum(x[1] for x in r), 'sum b', sum(x[2] for x in r))
