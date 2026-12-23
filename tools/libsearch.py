#!/usr/bin/env python3
"""Search a library INF's [LibraryClasses] order (and extra classes) for the link order the target has.

usage: libsearch.py <edk2 dir> <module build dir> <Lib BASE_NAME> <target order> [--extra A,B,...]
                    [--beam N] [--depth D] [--start A,B,...] [--inf path] [-- liborder args...]

<target order> is a comma-separated list of library instance BASE_NAMEs in the target's link order
(from funcorder.py --libs plus anything identified by hand); instances not in it are ignored.
Hill-climbs over the library's class list with tools/liborder.py as the oracle: moves of one class
to another position, and insertions of the --extra classes (which must resolve to instances already in
the module's GNUmakefile, i.e. build once with them reachable). Score: longest common subsequence of
the simulated order with the target order, ties broken by the number of out-of-order pairs. --beam
keeps the N best lists per step (default 1, plain hill climbing) for up to --depth steps (default
until no improvement), which lets it cross plateaus that need two edits. --start replaces the
library's current class list as the starting point. --inf names the library's INF when it is not
in the module's GNUmakefile (pass it to liborder with --add-inf after --). Arguments after -- go to
every liborder.py run (e.g. --add-inf, --edge for other libraries). Prints the best class list and its order.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from liborder import parse_inf  # noqa: E402


def lcs(a, b):
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def simulate(edk2, mdir, lib, orig, classes, passthru=()):
    args = [sys.executable, "-I", os.path.join(HERE, "liborder.py"), edk2, mdir, *passthru]
    for c in dict.fromkeys(orig):
        args += ["--drop", f"{lib}:{c}"]
    for c in classes:
        args += ["--edge", f"{lib}:{c}"]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    return [l.split()[0] for l in out.splitlines() if l.strip()]


def main():
    a = sys.argv[1:]
    passthru = a[a.index("--") + 1:] if "--" in a else []
    a = a[:a.index("--")] if "--" in a else a
    if len(a) < 4:
        sys.exit(__doc__)
    edk2, mdir, lib, target = a[0], a[1], a[2], a[3].split(",")
    extra = a[a.index("--extra") + 1].split(",") if "--extra" in a else []
    mk = open(os.path.join(mdir, "GNUmakefile")).read()
    inf = a[a.index("--inf") + 1] if "--inf" in a else None
    inf = inf or next(os.path.join(edk2, l.split("$(BIN_DIR)/")[1].rsplit("/OUTPUT", 1)[0].rsplit("/", 1)[0])
               for l in mk.split() if f"/{lib}/OUTPUT/" in l)
    if os.path.isdir(inf):
        inf = next(os.path.join(inf, f) for f in os.listdir(inf)
                   if f.endswith(".inf") and parse_inf(os.path.join(inf, f))[0].get("BASE_NAME", [""])[0] == lib)
    orig = parse_inf(inf)[1]

    def inversions(order):
        pos = {t: i for i, t in enumerate(target)}
        v = [pos[x] for x in order]
        return sum(1 for i in range(len(v)) for j in range(i + 1, len(v)) if v[i] > v[j])

    cache = {}

    def score(classes):
        key = tuple(classes)
        if key not in cache:
            order = [x for x in simulate(edk2, mdir, lib, orig, classes, passthru) if x in target]
            cache[key] = ((lcs(order, target), -inversions(order)), order)
        return cache[key]

    def neighbours(cur):
        for i in range(len(cur)):
            rest = cur[:i] + cur[i + 1:]
            for j in range(len(rest) + 1):
                if j != i:
                    yield rest[:j] + [cur[i]] + rest[j:]
        for c in extra:
            for j in range(len(cur) + 1):
                yield cur[:j] + [c] + cur[j:]

    beam_n = int(a[a.index("--beam") + 1]) if "--beam" in a else 1
    depth = int(a[a.index("--depth") + 1]) if "--depth" in a else 99
    start = a[a.index("--start") + 1].split(",") if "--start" in a else list(orig)
    best = start
    bs, bo = score(best)
    print(f"start {bs[0]}/{len(target)} inv {-bs[1]}", flush=True)
    beam = [best]
    for step in range(depth):
        pool = {}
        for cur in beam:
            for c in neighbours(cur):
                pool.setdefault(tuple(c), score(c)[0])
        if not pool:
            break
        ranked = sorted(pool, key=lambda k: pool[k], reverse=True)
        beam = [list(k) for k in ranked[:beam_n]]
        top = pool[ranked[0]]
        if top > bs:
            best, (bs, bo) = beam[0], score(beam[0])
            print(f"step {step + 1}: {bs[0]}/{len(target)} inv {-bs[1]}: {','.join(best)}", flush=True)
        elif beam_n == 1:
            break
        if bs[0] == len(target) and bs[1] == 0:
            break
    print("best classes:", ",".join(best))
    print("order:", " ".join(bo))
    missing = [t for t in target if t not in bo]
    if missing:
        print("target instances not reached:", " ".join(missing))


if __name__ == "__main__":
    main()
