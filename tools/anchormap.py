#!/usr/bin/env python3
"""Classify each non-exact function as dominant-anchor vs diffuse-permutation vs structural.

usage: anchormap.py MOD:FN [MOD:FN ...]

For each function: runs liveness.py (per-call callee-saved live-set diff) and rrdiff.py (reverse-rename
reg-subs + match ratio). Emits one line per function:
  <MOD:FN>  ratio=<rr>  calls_diff=<n>/<tot>  top_pair=<OURS->IMAGE>x<k>  frac=<k/n>  class=<ANCHOR|DIFFUSE|STRUCT?>
ANCHOR  = one (OURS-EXTRA,IMAGE-EXTRA) reg pair dominates the differing calls (>=50%).
DIFFUSE = differing calls spread across many pairs.
STRUCT? = flagged if built vs target insn count differs a lot (possible missing/extra body, G186-style),
          or if liveness save-sets differ in SIZE (not just naming).
"""
import os, re, sys, subprocess, collections

HERE = os.path.dirname(os.path.abspath(__file__))


def run(tool, mod, fn):
    r = subprocess.run([sys.executable if tool.endswith(".py") else tool,
                        os.path.join(HERE, tool), mod, fn] if tool.endswith(".py")
                       else [tool, mod, fn], capture_output=True, text=True)
    # the above is awkward; just call python
    return r


def live(mod, fn):
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "liveness.py"), mod, fn],
                       capture_output=True, text=True)
    return r.stdout + r.stderr


def rr(mod, fn):
    r = subprocess.run([sys.executable, os.path.join(HERE, "rrdiff.py"), mod, fn],
                       capture_output=True, text=True)
    return r.stdout + r.stderr


def classify(mod, fn):
    lv = live(mod, fn)
    rd = rr(mod, fn)
    # ratio + reg-sub spread from rrdiff
    mratio = re.search(r"ratio\s+([0-9.]+)", rd)
    ratio = mratio.group(1) if mratio else "?"
    subs = re.search(r"reg subs.*?:\s*\{(.*)\}", rd)
    nsubs = len(re.findall(r"\(", subs.group(1))) if subs else 0
    topsub = re.search(r"\('([^']+)',\s*'([^']+)'\):\s*(\d+)", subs.group(1)) if subs else None
    # liveness: save-set sizes + per-call differing pairs
    saves = re.findall(r"saves\s*\[([^\]]*)\]", lv)
    savesize = [len(s.split(",")) for s in saves[:2]]
    size_mismatch = len(set(savesize)) > 1
    pairs = []
    ncalls = ntot = 0
    for ln in lv.splitlines():
        if re.match(r"\s*c?a?l?l?#?\s*\d+\s+@0x", ln) or "call#" in ln:
            ntot += 1
        oe = re.search(r"OURS-EXTRA=\[([^\]]*)\]", ln)
        ie = re.search(r"IMAGE-EXTRA=\[([^\]]*)\]", ln)
        if oe or ie:
            ncalls += 1
            pairs.append((oe.group(1) if oe else "", ie.group(1) if ie else ""))
    cnt = collections.Counter(pairs)
    top = cnt.most_common(1)[0] if cnt else (("", ""), 0)
    frac = top[1] / ncalls if ncalls else 0
    cls = "ANCHOR" if frac >= 0.5 and ncalls >= 2 else ("DIFFUSE" if ncalls else "~exact?")
    struct = []
    if size_mismatch:
        struct.append("savesize-diff")
    note = ("  STRUCT?(" + ",".join(struct) + ")") if struct else ""
    return (f"{mod}:{fn}  rr={ratio}  calls_diff={ncalls}  nsubs={nsubs}  "
            f"top={top[0][0]}|{top[0][1]} x{top[1]} frac={frac:.2f}  {cls}{note}")


def main():
    for spec in sys.argv[1:]:
        mod, fn = spec.split(":")
        try:
            print(classify(mod, fn))
        except Exception as e:
            print(f"{spec}  ERROR {e}")


if __name__ == "__main__":
    main()
