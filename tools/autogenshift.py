#!/usr/bin/env python3
"""AutoGen.c line shift per module: target __LINE__ minus built __LINE__ at every AutoGen.c ASSERT.

usage: python3 -I tools/autogenshift.py [Module | Module@GUIDPREFIX ...] [--all] [--snap SNAP]
                                        [--fd TARGET.fd] [--json out.json] [-v]

Every ASSERT in a module's DEBUG/AutoGen.c (ASSERT_EFI_ERROR / ASSERT_RETURN_ERROR after each library
constructor call in ProcessLibraryConstructorList, destructor calls, etc.) compiles to
lea "AutoGen.c" -> rcx; line -> edx; call/jmp DebugAssert (tools/assertlines.py). The AutoGen.c file
name is the same in every module, so sites are paired by position, not by key:

  * target sites come from the target .efi disassembly, in address order; the BUILT sites come from
    the freshly generated AutoGen.c (each ASSERT's source line == its embedded DebugAssert __LINE__
    under -Oz), so `make genmake` alone reflects an INF edit -- a rebuild is NOT needed and the
    (possibly stale) built .efi is not read. If AutoGen.c is older than a source INF that feeds it the
    module is flagged STALE (run `make genmake`) and the tool exits non-zero; --verify-binary
    re-derives the built lines from a current .efi to self-check the AutoGen.c parse;
  * each built site is labelled from the built AutoGen.c (enclosing function, the call statement
    just before the ASSERT, i.e. which library constructor);
  * the two sequences are aligned by a small DP that rewards matched pairs and penalises a change of
    shift between consecutive pairs, so extra target constructors show up as unmatched target sites
    and the shift steps after them.

The built AutoGen.c is also summarised by block (GUID definitions, PCD blocks, constructor
prototypes, ...) with line ranges, so a shift can be read against where the blocks lie. NOTE: all
code in AutoGen.c (hence all ASSERTs) follows every declaration block, so a constant shift says only
"N more lines somewhere before the first ASSERT"; the per-block counts in the --json output are what
the cross-module solve (notes/slop/autogen-shift.md) works from.

--json also records each module's linked library instances (link order, from the module's
GNUmakefile) for the cross-module solve. Listings cached in out/autogenshift/. One summary line per
module on stdout; -v prints every site with the constructor it checks (from the built AutoGen.c).
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WORK = "out/autogenshift"


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gap = _load("gapaudit", "gapaudit.py")
al = _load("assertlines", "assertlines.py")

INS = re.compile(r"^\s*([0-9a-f]+):\s+(\S+)\s*(.*)$")


# ---------------------------------------------------------------- sites in a listing

def sites(efi, asm, want="AutoGen.c"):
    """[(addr, line, call_target_before)] for every ASSERT whose __FILE__ basename is `want`."""
    at = al.cstrings(open(efi, "rb").read())
    rows = [m.groups() for m in map(INS.match, open(asm)) if m]
    out = []
    for i, (a, op, args) in enumerate(rows):
        if op != "leaq" or "%rcx" not in args.split("#")[0]:
            continue
        m = re.search(r"# (0x[0-9a-f]+)", args)
        if not m:
            continue
        fname = at(int(m[1], 16))
        if not fname or fname.split("/")[-1] != want:
            continue
        line = None
        for _a2, op2, args2 in rows[max(0, i - 4):i] + rows[i + 1:i + 7]:
            m3 = re.match(r"\$(0x[0-9a-f]+), %edx", args2)
            if op2 == "movl" and m3:
                line = int(m3[1], 16)
            m4 = re.match(r"\$(0x[0-9a-f]+)$", args2)
            if op2 == "pushq" and m4 and line is None:
                line = int(m4[1], 16)
        # the constructor/destructor call this ASSERT checks: last direct call within 20 instructions
        # before it that is not DebugPrint/DebugAssertEnabled-style (those take an rcx/rdx setup).
        callee = None
        for _a2, op2, args2 in reversed(rows[max(0, i - 20):i]):
            if op2.startswith("call"):
                mm = re.match(r"(0x[0-9a-f]+)", args2)
                if mm:
                    callee = int(mm[1], 16)
                    break
        if line is not None:
            out.append((int(a, 16), line, callee))
    return out


# ---------------------------------------------------------------- built AutoGen.c

MODNAME = re.compile(r"^MODULE_NAME = (\S+)", re.M)


def build_dirs():
    """{module name: [module DEBUG dir]} for every module in the build tree. Keyed on AutoGen.c (NOT
    the per-module .efi): `make genmake` regenerates AutoGen.c but removes the .efi, and this tool
    reads the built __LINE__ from AutoGen.c, so it must find modules that have been genmade but not
    rebuilt. The module name comes from the sibling GNUmakefile's MODULE_NAME (authoritative across
    the guid-suffixed FFS copies), falling back to the directory name."""
    idx = {}
    for agc in glob.glob(os.path.join(ROOT, gap.BUILD, "**", "DEBUG", "AutoGen.c"), recursive=True):
        d = os.path.dirname(agc)
        gm = os.path.join(os.path.dirname(d), "GNUmakefile")
        name = None
        if os.path.exists(gm):
            m = MODNAME.search(open(gm, errors="replace").read())
            if m:
                name = m[1]
        if not name:
            parts = d.split(os.sep)
            name = parts[-3] if len(parts) >= 3 else parts[-2]
        idx.setdefault(name, []).append(d)
    return idx


def inf_index():
    """{INF basename: [source .inf paths]} over the local edk2 source tree (not the Build/ copies).
    Used only for the staleness guard; same-named INFs in different packages are all kept so the
    check errs toward warning."""
    idx = {}
    for p in glob.glob(os.path.join(ROOT, "edk2", "**", "*.inf"), recursive=True):
        if os.sep + "Build" + os.sep in p:
            continue
        idx.setdefault(os.path.basename(p)[:-4], []).append(p)
    return idx


FUNC = re.compile(r"^([A-Za-z_]\w*)\s*\($")
CALL = re.compile(r"^\s*(?:Status\s*=\s*)?([A-Za-z_]\w*)\s*\(")


def autogen_blocks(path):
    """Summarise the AutoGen.c: [(first, last, kind, detail)] blocks, and per-line function/call labels."""
    lines = open(path, errors="replace").read().split("\n")
    blocks, func, labels = [], None, {}
    last_call = None
    i = 0
    n = len(lines)

    def add(first, last, kind, detail=""):
        if blocks and blocks[-1][2] == kind and blocks[-1][1] >= first - 3 and kind in ("guid", "include"):
            blocks[-1] = (blocks[-1][0], last, kind, blocks[-1][3] + 1)
        else:
            blocks.append((first, last, kind, detail if detail else 1))

    while i < n:
        s = lines[i]
        ln = i + 1
        if s.startswith("#include"):
            add(ln, ln, "include")
        elif re.match(r"^GLOBAL_REMOVE_IF_UNREFERENCED\s+(CONST\s+)?EFI_GUID\s+(\w+)", s):
            add(ln, ln, "guid")
        elif re.match(r"^// Definition of (\w+ )*PCDs? (?:in|of)", s) or s.startswith("// Definition of"):
            blocks.append((ln, ln, "pcd-section", s[3:].strip()))
        elif re.match(r"^#define _PCD_TOKEN_(\w+)", s):
            name = re.match(r"^#define _PCD_TOKEN_(\w+)", s)[1]
            j = i + 1
            while j < n and lines[j].strip() and not lines[j].startswith("#define _PCD_TOKEN_"):
                j += 1
            body = "\n".join(lines[i:j])
            kind = ("pcd-fixed" if "FixedAtBuild" in body or "_PCD_VALUE_" in body and "_PCD_PATCHABLE" not in body and "LibPcdGet" not in body
                    else "pcd-patch" if "PATCHABLE" in body else "pcd-dyn")
            blocks.append((ln, j, kind, name))
            i = j
            continue
        m = FUNC.match(s)
        if m and i + 1 < n:
            func = m[1]
            fstart = ln
            # prototypes end with ");", definitions are followed by "{"
            j = i + 1
            while j < n and not lines[j].startswith(")"):
                j += 1
            if j < n and lines[j].startswith(");"):
                # prototype; include the preceding return-type/EFIAPI lines
                k = i
                while k > 0 and lines[k - 1].strip() and not lines[k - 1].startswith(("}", "//", "#")):
                    k -= 1
                blocks.append((k + 1, j + 1, "proto", func))
                func = None
                i = j + 1
                continue
            blocks.append((fstart, fstart, "func", func))
        if func:
            mc = CALL.match(s)
            if mc and mc[1] not in ("ASSERT", "ASSERT_EFI_ERROR", "ASSERT_RETURN_ERROR", "if", "DEBUG"):
                last_call = mc[1]
            if "ASSERT" in s:
                labels[ln] = (func, last_call)
        i += 1
    return blocks, labels, n


# ---------------------------------------------------------------- alignment

def align(t, b):
    """Monotone alignment of target lines t[] and built lines b[]: each match scores 1, a change of
    shift from the previous match costs 0.6. Returns [(ti or None, bi or None)]."""
    nt, nb = len(t), len(b)
    best = {}
    back = {}
    for i in range(nt):
        for j in range(nb):
            sh = t[i] - b[j]
            if sh < -50:  # implausible
                continue
            score, prev = 1.0, None
            for (pi, pj), v in best.items():
                if pi < i and pj < j:
                    s2 = v + 1.0 - (0 if t[pi] - b[pj] == sh else 0.6)
                    if s2 > score:
                        score, prev = s2, (pi, pj)
            best[(i, j)] = score
            back[(i, j)] = prev
    if not best:
        return [(i, None) for i in range(nt)] + [(None, j) for j in range(nb)]
    cur = max(best, key=lambda k: (best[k], -abs(t[k[0]] - b[k[1]])))
    pairs = []
    while cur:
        pairs.append(cur)
        cur = back[cur]
    pairs.reverse()
    out, ti, bj = [], 0, 0
    for i, j in pairs + [(nt, nb)]:
        while ti < i:
            out.append((ti, None))
            ti += 1
        while bj < j:
            out.append((None, bj))
            bj += 1
        if i < nt and j < nb:
            out.append((i, j))
        ti, bj = i + 1, j + 1
    return out


# ---------------------------------------------------------------- per module

def analyse(name, guid, pe, snap, dirs, verbose=False):
    key = name if guid is None else f"{name}_{guid[:8]}"
    # The built .efi is optional now (only --verify-binary reads it); AutoGen.c carries the __LINE__.
    efi, _map = gap.built_paths(name, guid, snap)
    tefi = os.path.join(ROOT, WORK, "tgt", key + ".efi")
    if not os.path.exists(tefi) or open(tefi, "rb").read() != pe:
        open(tefi, "wb").write(pe)
    return {"module": key, "name": name, "guid": guid, "efi": efi, "tefi": tefi,
            "ts": os.path.join(ROOT, WORK, key + ".tgt.s"), "bs": os.path.join(ROOT, WORK, key + ".built.s")}


def finish(job, dirs, inf_index=None, verify_binary=False):
    t = sites(job["tefi"], job["ts"])
    cands = dirs.get(job["name"], [])
    if job["guid"]:
        # extra FFS copies build in <pkg>/<Module>/<guid>/DEBUG; the default copy in <pkg>/<INF base>/DEBUG
        own = [d for d in cands if d.split(os.sep)[-2].upper() == job["guid"]]
        default = [d for d in cands if not re.match(r"^[0-9a-fA-F]{8}-", d.split(os.sep)[-2])]
        cands = own or default or cands
    agc = os.path.join(cands[0], "AutoGen.c") if cands else None
    blocks, labels, nlines = autogen_blocks(agc) if agc else ([], {}, 0)
    libs = []
    if agc:
        gm = os.path.join(os.path.dirname(os.path.dirname(agc)), "GNUmakefile")
        if os.path.exists(gm):
            txt = open(gm).read().split("STATIC_LIBRARY_FILES =", 1)[-1].split("\n\n", 1)[0]
            libs = re.findall(r"/(\w+)\.lib", txt)  # link order; the module's own .lib last
    # Built __LINE__ come from the FRESH AutoGen.c, NOT the compiled .efi: every AutoGen ASSERT's
    # source line equals its embedded DebugAssert __LINE__ immediate under -Oz (verified identical to
    # the binary on a clean build). `make genmake` rewrites AutoGen.c WITHOUT recompiling, so the
    # .efi's immediates go stale after an INF edit and must never be the source of truth here.
    bl = sorted(labels.keys())
    # Staleness guard: AutoGen.c must be at least as new as every source INF that feeds it (the module
    # INF + its library INFs). If not, the user edited an INF but has not re-run `make genmake`, so bl
    # is stale -- report loudly rather than silently returning the old shift.
    stale = []
    if agc and inf_index:
        ag_mtime = os.path.getmtime(agc)
        for base in [job["name"]] + libs:
            for p in inf_index.get(base, ()):
                if os.path.getmtime(p) > ag_mtime + 1:
                    stale.append(os.path.relpath(p, ROOT))
    # Optional self-check: when the .efi is current, re-derive the built lines from the binary and
    # confirm they still match AutoGen.c (guards against a future AutoGen format change breaking the
    # source parse). Off by default so the genmake-only path stays fast and needs no rebuilt binary.
    drift = None
    if verify_binary and agc and job.get("efi") and os.path.exists(job["efi"]):
        gap.disassemble([(job["efi"], job["bs"])])
        bbin = sorted(s[1] for s in sites(job["efi"], job["bs"]))
        if bbin != bl:
            drift = {"binary": bbin, "autogen": bl}
    tl = [s[1] for s in t]
    rows = []
    for i, j in align(tl, bl):
        lt = tl[i] if i is not None else None
        lb = bl[j] if j is not None else None
        lab = labels.get(lb, ("?", "?")) if lb is not None else ("", "")
        rows.append({"target": lt, "built": lb, "shift": (lt - lb) if lt is not None and lb is not None else None,
                     "func": lab[0], "call": lab[1]})
    shifts = [r["shift"] for r in rows if r["shift"] is not None]
    first = shifts[0] if shifts else None
    job.update({"autogen": os.path.relpath(agc, ROOT) if agc else None, "lines": nlines, "libs": libs,
                "blocks": blocks, "sites": rows, "first_shift": first, "stale": sorted(set(stale)),
                "drift": drift, "shifts": sorted(set(shifts)), "n_target": len(tl), "n_built": len(bl)})
    return job


def summary(job):
    if job.get("status"):
        return f"{job['module']:34} {job['status']}"
    if not job["n_target"] and not job["n_built"]:
        return f"{job['module']:34} no AutoGen.c ASSERT sites"
    seq = []
    for r in job["sites"]:
        if r["shift"] is None:
            seq.append("T+" if r["target"] is not None else "B+")
        else:
            seq.append(f"{r['shift']:+d}")
    # compress runs
    comp, prev, cnt = [], None, 0
    for s in seq + [None]:
        if s == prev:
            cnt += 1
            continue
        if prev is not None:
            comp.append(prev if cnt == 1 else f"{prev}x{cnt}")
        prev, cnt = s, 1
    fs = job["first_shift"]
    flag = ""
    if job.get("stale"):
        flag += "  *** STALE: run `make genmake` (AutoGen.c older than " + job["stale"][0] + (
            f" +{len(job['stale'])-1} more" if len(job["stale"]) > 1 else "") + ") ***"
    if job.get("drift"):
        flag += "  *** TOOL-DRIFT: AutoGen.c parse != binary; check autogenshift.sites/autogen_blocks ***"
    return (f"{job['module']:34} first={'?' if fs is None else f'{fs:+d}':>5}  sites t={job['n_target']:<2} "
            f"b={job['n_built']:<2}  {' '.join(comp)}{flag}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modules", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--snap", default=gap.SNAP)
    ap.add_argument("--fd", default=gap.FD)
    ap.add_argument("--json")
    ap.add_argument("--verify-binary", action="store_true",
                    help="also disassemble the built .efi and confirm its DebugAssert __LINE__ still "
                         "match AutoGen.c (self-check for format drift; needs a current build)")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    os.makedirs(os.path.join(ROOT, WORK, "tgt"), exist_ok=True)
    mods = gap.target_modules(os.path.join(ROOT, a.fd))
    counts = {}
    for n, _g, _p in mods:
        counts[n] = counts.get(n, 0) + 1
    want = set(a.modules)
    dirs = build_dirs()
    infs = inf_index()
    jobs = []
    seen = set()
    for n, g, pe in mods:
        label = n if counts[n] == 1 else f"{n}@{g[:8]}"
        if not a.all and not (n in want or label in want or any(w.startswith(n + "@") and g.startswith(w.split("@")[1].upper()) for w in want)):
            continue
        if (n, g) in seen:
            continue
        seen.add((n, g))
        jobs.append(analyse(n, g if counts[n] > 1 else None, pe, a.snap, dirs))
    # Only the target .efi must be disassembled; the built side is read from the fresh AutoGen.c.
    gap.disassemble([(j["tefi"], j["ts"]) for j in jobs if "tefi" in j])
    res = []
    for j in jobs:
        if "tefi" in j:
            j = finish(j, dirs, infs, a.verify_binary)
        res.append(j)
        print(summary(j))
        if a.v and j.get("sites"):
            for r in j["sites"]:
                sh = "" if r["shift"] is None else f"{r['shift']:+d}"
                print(f"    target={r['target']!s:>5} built={r['built']!s:>5} {sh:>4}  {r['func']} / {r['call']}")
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(res, fh, indent=1, default=str)
    # Fail loudly: a stale AutoGen.c (INF edited, genmake not re-run) or a parse/binary drift must not
    # pass silently -- several lanes trust this tool's "no change" verdict.
    if any(j.get("stale") or j.get("drift") for j in res):
        sys.stderr.write("autogenshift: STALE or DRIFT detected (see *** above); "
                         "run `make genmake` (and `--verify-binary` needs a current `make build`).\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
