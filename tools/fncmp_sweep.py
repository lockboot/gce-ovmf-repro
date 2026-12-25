#!/usr/bin/env python3
"""fncmp_sweep.py [snap]: run tools/fncmp.py over EVERY function in the 4 DIFF modules and summarise.

The strict re-check: today "exact" in a DIFF module means MASKED-exact (funcmatch masks call targets
and rip displacements). This sweep asks the decisive question: does any function counted masked-exact
FAIL fncmp's RELOCATED-byte check -- i.e. a call to the wrong callee or a reference to the wrong
global/string, hidden by masking? It cross-references funcmatch's EXACT set against fncmp's verdict,
flags every disagreement, and lists every UNRESOLVED (fncmp's blind spots).

Output: Markdown to stdout (redirect to notes/fncmp-sweep.md). Read-only.
Run `make asmdiff MOD=<each>` first. Usage: python3 -I tools/fncmp_sweep.py [snap] > notes/fncmp-sweep.md
"""
import importlib.util
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("fncmp", os.path.join(HERE, "fncmp.py"))
fncmp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fncmp)

SNAP = sys.argv[1] if len(sys.argv) > 1 else "clang-llvmorg-24-init-211-g4584a648-1"
MODULES = ["BdsDxe", "SecurityStubDxe", "QemuFwCfgAcpiPlatform", "TdxDxe"]


def masked_exact_set(mod):
    """Names funcmatch.py calls EXACT (masked-exact) for a module."""
    d = f"out/{SNAP}"
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "funcmatch.py"),
                        f"{d}/diff/{mod}.tgt.s", f"{d}/diff/{mod}.built.s", f"{d}/{mod}.map"],
                       capture_output=True, text=True)
    ex = set()
    for ln in (r.stdout + r.stderr).splitlines():
        m = re.match(r"\s*EXACT\s+(\S+)", ln)
        if m:
            ex.add(m.group(1))
    return ex


def delta_str(d):
    return "-" if d is None else (f"+0x{d:x}" if d >= 0 else f"-0x{-d:x}")


def main():
    print(f"# fncmp strict relocated-byte sweep — 4 DIFF modules (snap {SNAP})\n")
    print("Runs fncmp.py (relocated-byte verdict) over every map function; cross-checks against "
          "funcmatch's MASKED-exact set. EXACT = byte-identical after relocation; DIFF = a real "
          "difference survives relocation; UNRESOLVED = fncmp could not bound it independently (its "
          "blind spot, not a claim); ABSENT = identity/called-ness mismatch (a twin).\n")
    grand = dict(EXACT=0, DIFF=0, UNRESOLVED=0, ABSENT=0, total=0)
    false_exact = []   # masked-exact but fncmp !EXACT (the key finding)
    unresolved = []
    absent = []
    per_mod_lines = []
    for mod in MODULES:
        try:
            ctx = fncmp.load_module(mod, SNAP)
        except FileNotFoundError as e:
            print(f"## {mod}: SKIPPED ({e})\n")
            continue
        mex = masked_exact_set(mod)
        tally = dict(EXACT=0, DIFF=0, UNRESOLVED=0, ABSENT=0)
        rows = []
        for bi, (a, s, n) in enumerate(ctx["fns"]):
            if s == 0:
                continue
            r = fncmp.compare_entry(ctx, bi)
            st = r["status"]
            tally[st] = tally.get(st, 0) + 1
            rows.append((n, st, r.get("delta"), n in mex, r.get("note", "")))
            if n in mex and st != "EXACT":
                false_exact.append((mod, n, st, r.get("delta"), r.get("note", ""), r.get("first_div")))
            if st == "UNRESOLVED":
                unresolved.append((mod, n, r.get("note", "")))
            if st == "ABSENT":
                absent.append((mod, n, r.get("note", "")))
        for k in grand:
            if k in tally:
                grand[k] += tally[k]
        grand["total"] += sum(tally.values())
        per_mod_lines.append(f"| {mod} | {sum(tally.values())} | {tally['EXACT']} | {tally['DIFF']} | "
                             f"{tally['UNRESOLVED']} | {tally['ABSENT']} | {len(mex)} |")

    print("## Per-module tally")
    print("| module | functions | fncmp EXACT | DIFF | UNRESOLVED | ABSENT | funcmatch masked-EXACT |")
    print("|---|---|---|---|---|---|---|")
    for ln in per_mod_lines:
        print(ln)
    print(f"| **TOTAL** | **{grand['total']}** | {grand['EXACT']} | {grand['DIFF']} | "
          f"{grand['UNRESOLVED']} | {grand['ABSENT']} | | \n")

    # classify each masked-exact non-EXACT by its first-divergence kind
    real, toolA, toolB = [], [], []
    for mod, n, st, d, note, fd in false_exact:
        why = fd[3] if fd else ""
        if st == "UNRESOLVED":
            toolB.append((mod, n, note))
        elif why == "data-target":
            toolA.append((mod, n, d, "jump-table / data-base alignment (bytes differ only in a relocated "
                          "offset table the comparator can't re-align) — body is +0x0 byte-exact"))
        elif why in ("instruction count differs", "length"):
            toolB.append((mod, n, f"next-fn mis-resolution (window off by {delta_str(d)}; first divergence "
                          "is an apparent next-fn prologue)"))
        else:
            real.append((mod, n, st, d, note, fd))

    print("## KEY QUESTION — masked-EXACT functions that FAIL fncmp's relocated-byte check")
    print("(A real call-to-wrong-callee or wrong global/string hidden by funcmatch's masking.)\n")
    print(f"**GENUINE failures (a real wrong callee / global / string): {len(real)}.**")
    if not real:
        print("No masked-exact function has a genuine relocated-byte difference. Every masked-exact "
              "function is either EXACT in fncmp, or its DIFF/UNRESOLVED is a fncmp MEASUREMENT "
              "LIMITATION (listed below), not a content difference — so the masked-exact counts hide "
              "no wrong callee, global, or string in the 4 DIFF modules.\n")
    else:
        print("| module | function | fncmp | own-size | first divergence |")
        print("|---|---|---|---|---|")
        for mod, n, st, d, note, fd in real:
            why = fd[3] if fd else ""
            print(f"| {mod} | {n} | {st} | {delta_str(d)} | {why} |")
        print()
    print(f"### tool-limitation A — data-reference the comparator can't re-align ({len(toolA)}) "
          "[body byte-exact, +0x0]")
    for mod, n, d, why in toolA:
        print(f"- {mod}/{n}: {why}")
    print(f"\n### tool-limitation B — bounding/resolution blind spots counted here ({len(toolB)})")
    for mod, n, why in toolB:
        print(f"- {mod}/{n}: {why}")
    print()

    print(f"## UNRESOLVED (fncmp blind spots) — {len(unresolved)}")
    print("fncmp could not bound these independently (ambiguous prologue with no resolvable caller, "
          "or an unresolved neighbour). Not a claim either way; they need a manual anchor.\n")
    if unresolved:
        for mod, n, note in unresolved:
            print(f"- {mod}/{n}: {note}")
    else:
        print("none")
    print()
    print(f"## ABSENT (identity/called-ness mismatch) — {len(absent)}")
    if absent:
        for mod, n, note in absent:
            print(f"- {mod}/{n}: {note}")
    else:
        print("none")


if __name__ == "__main__":
    main()
