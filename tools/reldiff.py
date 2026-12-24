#!/usr/bin/env python3
"""Classify what changed between two GCE OVMF releases (two .fd images), module by module.

usage: reldiff.py <A.fd> <B.fd> <workdir> [--all | Module ...]

Both inputs are Google's stripped release binaries (no linker map for either). For every module
whose bytes differ between A and B, it disassembles both copies (one Docker llvm-objdump run) and
classifies the difference into:
  (a) line  -- embedded ASSERT __LINE__ changes (tools/assertlines.py): per source file, the
               set of (file, expr) asserts whose line number moved, and the dominant delta. Shows
               where Google added/removed lines in that file between the two CLs.
  (b) str   -- string-pool changes (tools/strdiff.pools): pieces present in only one image.
  (c) code  -- function body changes: the fully-masked instruction multiset differs (masking
               branch/rip targets AND bare immediates, so a pure __LINE__ or pool-address shift
               does NOT count as code).
  (d) layout-- fully-masked multiset is equal but the sequence differs: same code, reordered.
A module can fall in several. Prints a per-module table; with details per module below it.
"""
import argparse
import collections
import importlib.util
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGE = os.environ.get("IMAGE", "goog-edk2:build")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compare = _load("compare")
asmdiff = _load("asmdiff")
strdiff = _load("strdiff")
assertlines = _load("assertlines")

IMM = re.compile(r"\$0x[0-9a-f]+")
# Each Google build runs in a fresh sandbox, so __FILE__ assert paths embed a per-build hash
# (/build/work/<hex>/google3/...) that differs between any two releases but is not a source change.
BUILDHASH = re.compile(r"/build/work/[0-9a-f]{8,}/")


def canon(s):
    return BUILDHASH.sub("/build/work/*/", s)


def masked(asm_path, code_end):
    """Fully-masked instruction list for the CODE region only (addr < code_end): asmdiff.norm
    (branch/rip targets masked) + bare immediates -> $I. The merged string/rodata pool is appended
    inside .text and llvm-objdump disassembles it as junk, so comparing it would make every string
    change look like a code change; code_end (the first string-pool byte) cuts it off."""
    return [IMM.sub("$I", ins) for ins, a in asmdiff.norm(asm_path) if int(a, 16) < code_end]


def code_end(pe):
    """RVA where real code ends = the earliest merged-pool/rodata string piece (strdiff). The LLD
    layout puts all code before the .rodata.str pools, so this is a safe cut. Big if no strings."""
    a, u = strdiff.pools(pe)
    rvas = list(a.values()) + list(u.values())
    return min(rvas) if rvas else 1 << 62


def modules(fd):
    """{key: PE} keyed by UI name, or <Name>@<GUID8> for a duplicated name."""
    seen = {}
    for g, n, _pe in compare.mods_with_guid(fd):
        seen.setdefault(n, []).append(g)
    out = {}
    for g, n, pe in compare.mods_with_guid(fd):
        out[n if len(seen[n]) == 1 else f"{n}@{g[:8]}"] = pe
    return out


def text(pe):
    """The .text section bytes (the code+merged-string pool), or b'' if absent."""
    for name, _va, data in strdiff.sections(pe):
        if name == ".text":
            return data
    return b""


def line_deltas(aefi, aasm, befi, basm):
    """{file: [(delta, count)]} dominant line deltas, and the raw per-assert list, A vs B."""
    a = assertlines.sites(aefi, aasm)
    b = assertlines.sites(befi, basm)
    ak = {(f, d): l for f, l, d in a}
    bk = {(f, d): l for f, l, d in b}
    perfile = collections.defaultdict(list)
    moved = []
    for key in sorted(set(ak) | set(bk)):
        la, lb = ak.get(key), bk.get(key)
        if la != lb:
            moved.append((key[0], la, lb, key[1]))
            if la is not None and lb is not None:
                perfile[key[0]].append(la - lb)
    dom = {f: collections.Counter(ds).most_common() for f, ds in perfile.items()}
    return dom, moved


def main():
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("workdir")
    ap.add_argument("mods", nargs="*")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    A, B = modules(args.a), modules(args.b)
    keys = args.mods or sorted(set(A) & set(B))
    # "Differing" = .text differs (headers/debug dirs/timestamps always differ whole-PE).
    diff = [k for k in keys if k in A and k in B and text(A[k]) != text(B[k])]

    wd = os.path.abspath(args.workdir)
    os.makedirs(os.path.join(wd, "a"), exist_ok=True)
    os.makedirs(os.path.join(wd, "b"), exist_ok=True)
    for k in diff:
        open(os.path.join(wd, "a", k + ".efi"), "wb").write(A[k])
        open(os.path.join(wd, "b", k + ".efi"), "wb").write(B[k])
    script = []
    for side in ("a", "b"):
        for k in diff:
            script.append(f"llvm-objdump -d --no-show-raw-insn '/w/{side}/{k}.efi' > '/w/{side}/{k}.s'")
    if script:
        subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}",
                        "-v", f"{wd}:/w", IMAGE, "bash", "-c", " && ".join(script)], check=True)

    rows = []
    for k in diff:
        ae, be = os.path.join(wd, "a", k + ".efi"), os.path.join(wd, "b", k + ".efi")
        as_, bs_ = os.path.join(wd, "a", k + ".s"), os.path.join(wd, "b", k + ".s")
        ma, mb = masked(as_, code_end(A[k])), masked(bs_, code_end(B[k]))
        code = collections.Counter(ma) != collections.Counter(mb)
        aA, aU = strdiff.pools(A[k])
        bA, bU = strdiff.pools(B[k])
        strs = ({canon(s) for s in aA} != {canon(s) for s in bA}) or \
               ({canon(s) for s in aU} != {canon(s) for s in bU})
        dom, moved = line_deltas(ae, as_, be, bs_)
        # layout-only: .text differs but the masked code is identical and no string/line change --
        # the difference is pure addressing (XIP rebase, reordered functions, data-offset shifts).
        layout = not (code or strs or moved)
        rows.append((k, len(A[k]), len(B[k]), bool(moved), strs, code, layout, dom, moved,
                     (aA, aU, bA, bU)))

    print(f"{'module':26} {'A size':>8} {'B size':>8}  line str code layout")
    for k, sa, sb, ln, st, co, la, dom, moved, _ in rows:
        f = lambda x: " Y " if x else " . "
        print(f"{k:26} {sa:8} {sb:8}  {f(ln)} {f(st)} {f(co)}  {f(la)}")
    n = len(rows)
    print(f"\n# {n} differing modules: "
          f"{sum(r[3] for r in rows)} with line shifts, {sum(r[4] for r in rows)} string, "
          f"{sum(r[5] for r in rows)} code, {sum(r[6] for r in rows)} layout-only-component")
    return rows


if __name__ == "__main__":
    main()
