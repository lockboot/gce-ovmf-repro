#!/usr/bin/env python3
"""Order-free masked instruction multiset diff of one function (see shapediff.py for args)."""
import collections, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from shapediff import dis, mask
tgt, blt, ts, te, bs, be = sys.argv[1:7]
T = collections.Counter(mask(x[1]) for x in dis(tgt, ts, te))
B = collections.Counter(mask(x[1]) for x in dis(blt, bs, be))
print('target-only:', sum((T - B).values()), ' built-only:', sum((B - T).values()))
for k, v in sorted((T - B).items(), key=lambda x: -x[1]):
    print('  < %3d %s' % (v, k))
for k, v in sorted((B - T).items(), key=lambda x: -x[1]):
    print('  > %3d %s' % (v, k))
