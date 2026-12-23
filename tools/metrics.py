#!/usr/bin/env python3
"""Byte- and function-level progress metrics for the modules that are not yet byte-identical.

usage: metrics.py <target.fd> <outdir> <compare.txt> [--tip SHA] [--write]

For every DIFF module in <compare.txt> (output of tools/compare.py, including the per-FILE_GUID
<Name>@<GUID8> copies) it disassembles the target copy and our build with llvm-objdump (one Docker
run for all modules), runs tools/funcmatch.py against the build's linker map, and collects:
  - differing bytes (ndiff from compare.txt) and the two module sizes;
  - functions exact / total (funcmatch's "N/M functions exact", over our build's functions).
Prints a per-module table and totals. With --write it also
  - appends one row to notes/metrics.csv (the history over time),
  - rewrites notes/metrics.md (per-module table with the change since the previous run),
  - updates the <!-- metrics:begin/end --> block in README.md (one-line totals with deltas).
"""
import csv
import datetime
import glob
import importlib.util
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IMAGE = os.environ.get("IMAGE", "goog-edk2:build")
X64 = os.path.join(ROOT, "edk2", "Build", "OvmfX64", "DEBUG_CLANGDWARF", "X64")

spec = importlib.util.spec_from_file_location("compare", os.path.join(HERE, "compare.py"))
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


def diff_modules(compare_txt):
    """{module key: (target size, built size, ndiff)} for DIFF lines."""
    out = {}
    for line in open(compare_txt):
        p = line.split()
        if len(p) >= 2 and p[1] == "DIFF":
            kv = dict(x.split("=", 1) for x in p[2:] if "=" in x)
            out[p[0]] = (int(kv["target"]), int(kv["built"]), int(kv["ndiff"]))
    return out


def map_for(outdir, key):
    """The linker map of our build of <key>. A duplicated module's copies build in
    <Name>/<FILE_GUID>/ (overridden GUID) or <Name>/<Name>/ (the INF's own FILE_GUID)."""
    name, _, g8 = key.partition("@")
    if not g8:
        p = os.path.join(outdir, name + ".map")
        return p if os.path.exists(p) else None
    default = None
    for d in glob.glob(os.path.join(X64, "**", name, "*", "OUTPUT", name + ".map"), recursive=True):
        sub = os.path.basename(os.path.dirname(os.path.dirname(d)))
        if sub.upper().startswith(g8):
            return d
        if sub == name:
            default = d
    return default


def main():
    argv = sys.argv[1:]
    tip = ""
    if "--tip" in argv:
        i = argv.index("--tip")
        tip = argv[i + 1]
        del argv[i:i + 2]
    write = "--write" in argv
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 3:
        sys.exit(__doc__)
    fd, outdir, cmp_txt = args
    mods = diff_modules(cmp_txt)

    work = os.path.join(outdir, "metrics")
    os.makedirs(os.path.join(work, "tgt"), exist_ok=True)
    # Target copies: plain UI name, or <Name>@<GUID8> for duplicates.
    names = {}
    for g, n, _pe in compare.mods_with_guid(fd):
        names.setdefault(n, []).append(g)
    for g, n, pe in compare.mods_with_guid(fd):
        key = n if len(names[n]) == 1 else f"{n}@{g[:8]}"
        if key in mods:
            open(os.path.join(work, "tgt", key + ".efi"), "wb").write(pe)
    built = {}
    for key in mods:
        name, _, g8 = key.partition("@")
        if g8:
            g = next(x for x in names[name] if x.startswith(g8))
            built[key] = compare.built_path(outdir, name, g)
        else:
            built[key] = os.path.join(outdir, name + ".efi")

    # One container for all disassembly.
    script = []
    for key in mods:
        script.append(f"llvm-objdump -d --no-show-raw-insn '/o/metrics/tgt/{key}.efi' > '/o/metrics/{key}.tgt.s'")
        rel = os.path.relpath(built[key], outdir)
        script.append(f"llvm-objdump -d --no-show-raw-insn '/o/{rel}' > '/o/metrics/{key}.built.s'")
    subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-v",
                    f"{os.path.abspath(outdir)}:/o", IMAGE, "bash", "-c", " && ".join(script)], check=True)

    rows = []
    for key in sorted(mods):
        tsz, bsz, nd = mods[key]
        m = map_for(outdir, key)
        exact = total = None
        if m:
            r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "funcmatch.py"),
                                os.path.join(work, key + ".tgt.s"), os.path.join(work, key + ".built.s"), m],
                               capture_output=True, text=True)
            mm = re.search(r"# (\d+)/(\d+) functions exact", r.stdout)
            if mm:
                exact, total = int(mm[1]), int(mm[2])
        rows.append((key, tsz, bsz, nd, exact, total))

    tb = sum(r[3] for r in rows)
    fx = sum(r[4] or 0 for r in rows)
    ft = sum(r[5] or 0 for r in rows)
    print(f"{'module':28} {'target':>8} {'built':>8} {'ndiff':>8}  functions exact")
    for key, tsz, bsz, nd, ex, to in rows:
        fn = f"{ex}/{to}" if to is not None else "n/a"
        print(f"{key:28} {tsz:8} {bsz:8} {nd:8}  {fn}")
    print(f"TOTAL {len(rows)} DIFF modules: {tb} differing bytes; {ft - fx} of {ft} functions not exact")
    if not write:
        return

    hist = os.path.join(ROOT, "notes", "metrics.csv")
    prev = None
    prev_mods = {}
    if os.path.exists(hist):
        with open(hist) as f:
            hrows = list(csv.DictReader(f))
        prev = hrows[-1] if hrows else None
    mdpath = os.path.join(ROOT, "notes", "metrics.md")
    if os.path.exists(mdpath):
        for line in open(mdpath):
            p = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(p) >= 5 and p[0] not in ("module", "---", "") and p[3].isdigit():
                prev_mods[p[0]] = (int(p[3]), p[4])
    ident = sum(1 for line in open(cmp_txt) if len(line.split()) >= 2 and line.split()[1] in ("IDENTICAL", "REBASED"))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    new = {"utc": now, "tip": tip, "identical": ident, "diff_modules": len(rows), "diff_bytes": tb,
           "functions_not_exact": ft - fx, "functions_total": ft}
    exists = os.path.exists(hist)
    with open(hist, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(new))
        if not exists:
            w.writeheader()
        w.writerow(new)

    def delta(cur, key):
        if not prev or prev.get(key, "") == "":
            return ""
        d = cur - int(prev[key])
        return f" ({d:+d})" if d else " (=)"

    with open(mdpath, "w") as f:
        f.write("# Byte and function metrics for non-identical modules\n\n")
        f.write(f"Generated by `make metrics` at {now}" + (f", goog-repro `{tip}`" if tip else "") +
                ". History: `notes/metrics.csv`. Change is against the previous run.\n\n")
        f.write(f"Totals: {len(rows)} modules, {tb} differing bytes{delta(tb, 'diff_bytes')}, "
                f"{ft - fx} of {ft} functions not exact{delta(ft - fx, 'functions_not_exact')}.\n\n")
        f.write("| module | target | built | ndiff | functions exact | change |\n|---|---|---|---|---|---|\n")
        for key, tsz, bsz, nd, ex, to in rows:
            fn = f"{ex}/{to}" if to is not None else "n/a"
            ch = ""
            if key in prev_mods:
                pn, pf = prev_mods[key]
                parts = []
                if nd != pn:
                    parts.append(f"bytes {nd - pn:+d}")
                if fn != pf:
                    parts.append(f"fns {pf} -> {fn}")
                ch = ", ".join(parts)
            elif prev_mods:
                ch = "new"
            f.write(f"| {key} | {tsz} | {bsz} | {nd} | {fn} | {ch} |\n")

    readme = os.path.join(ROOT, "README.md")
    text = open(readme).read()
    block = ("<!-- metrics:begin -->\n"
             f"Not yet byte-identical: {len(rows)} modules, **{tb}** differing bytes{delta(tb, 'diff_bytes')}, "
             f"**{ft - fx}** of {ft} functions not exact{delta(ft - fx, 'functions_not_exact')} "
             f"(as of {now}; per module: `notes/metrics.md`, history: `notes/metrics.csv`).\n"
             "<!-- metrics:end -->")
    if "<!-- metrics:begin -->" in text:
        text = re.sub(r"<!-- metrics:begin -->.*?<!-- metrics:end -->", block, text, flags=re.S)
    else:
        text = text.replace("<!-- progress:end -->", "<!-- progress:end -->\n\n" + block, 1)
    open(readme, "w").write(text)


if __name__ == "__main__":
    main()
