#!/usr/bin/env bash
#
# passdiff.sh MODULE FN VARIANT_A [VARIANT_B] [--changed] [--context N] [--list]
#
# Show the FIRST LLVM pass at which two source variants' per-function IR/MIR diverges, so you can see
# which optimisation (middle-end) or codegen (MIR) pass turns a source difference into the byte
# difference. Compiles each variant as the real build does (the captured per-TU flags from irlab/
# variants' ctx) with the PINNED clang, scoped to one function via -mllvm -filter-print-funcs=FN, and
# dumping per-pass IR via -mllvm -print-after-all (covers both the new-PM IR passes and the MIR codegen
# passes; register-allocation / scheduling residuals live in the MIR half). It then walks the two
# per-pass dump sequences and prints the first pass whose dump differs, with a short diff.
#
#   MODULE FN       the module and function (keys the ctx: exact flags + reference object)
#   VARIANT_A       a .c file (a full TU variant). Compared against VARIANT_B.
#   VARIANT_B       optional; defaults to the captured baseline source.c in the ctx.
#   --changed       use -print-changed=diff (compact: only passes that changed the IR) instead of
#                   -print-after-all. Lighter, but middle-end IR only (misses MIR codegen passes).
#   --context N     lines of diff context to show for the first diverging pass (default 8).
#   --list          just list the per-pass dump headers for VARIANT_A (to learn pass names), no diff.
#
# Read-only w.r.t. edk2; writes only scratch under the ctx dir. Requires the ctx to be captured
# (variants.py does this automatically on first use); `--recapture` is not needed here since passdiff
# compiles the variant files you pass, using only the ctx's captured FLAGS.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/.."                      # ROOT = work/build, where variants.py expects to run
exec python3 - "$@" <<'PY'
import sys, os, re, difflib, shutil
sys.path.insert(0, "tools")
import variants as V

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opts = [a for a in sys.argv[1:] if a.startswith("--")]
if len(args) < 3:
    sys.exit("usage: passdiff.sh MODULE FN VARIANT_A [VARIANT_B] [--changed] [--context N] [--list]")
mod, fn, var_a = args[0], args[1], args[2]
var_b = args[3] if len(args) > 3 else None
use_changed = "--changed" in opts
do_list = "--list" in opts
ctxN = 8
at_pass = None                       # --at SUBSTR: show the diff at the first pass whose header matches,
for o in opts:                       # skipping earlier divergences (e.g. past an inline-asm pin, to see
    if o.startswith("--context"):    # where register allocation actually diverges)
        ctxN = int(o.split("=", 1)[1]) if "=" in o else 8
    if o.startswith("--at"):
        at_pass = o.split("=", 1)[1] if "=" in o else None

meta = V.load_ctx(mod, fn, V.SNAP, None, False)
cdir = V.ctx_dir(mod, fn)
baseline = os.path.join(cdir, "source.c")
if var_b is None:
    var_b = baseline
for p in (var_a, var_b):
    if not os.path.exists(p):
        sys.exit(f"[passdiff] variant not found: {p}")

PRINT = (["-mllvm", "-print-changed=diff"] if use_changed else ["-mllvm", "-print-after-all"])
PRINT += ["-mllvm", f"-filter-print-funcs={fn}"]

def build_argv(variant_host, obj_host):
    """Munge the captured argv to compile `variant_host` to `obj_host`, as irlab._xform does for the
    source swap / -o / depfile / DEBUG-include remap, then append the per-pass print flags."""
    argv, new, i = meta["argv"], [], 0
    while i < len(argv):
        a = argv[i]
        if a == "-o":
            new += ["-o", obj_host]; i += 2; continue
        if a == meta["src"]:
            new.append(V.cpath(os.path.abspath(variant_host))); i += 1; continue
        if a.startswith(("-MMD", "-MD", "-MF", "-MT", "-MP")):
            i += 1; continue
        if a == "-I" + meta["debug_dir"]:
            new.append("-I" + V.cpath(os.path.join(cdir, "debug"))); i += 1; continue
        new.append(a); i += 1
    return new + PRINT

# matches both the new-PM IR header "*** IR Dump After PASS on SCOPE ***" and the MIR codegen header
# "# *** IR Dump After PASS (id) ***:" (leading '# ', trailing ':'); not the "# Machine code for..." body line
HDR = re.compile(r"^#?\s*\*\*\*\s*(?:IR|MIR)\s+Dump\s+(?:After|Before|At Start)\b.*\*\*\*:?\s*$")

_DBGLINE = re.compile(r"^\s*#dbg_")
def norm(lines):
    """Drop debug-info noise so the compare sees CODE, not line-number metadata: remove #dbg_* records,
    strip !dbg/!DIAssignID attachments, and collapse every metadata node number (!123 -> !N) so a
    renumbering between variants is not a diff. SSA value numbers (%12) are left as-is, so passdiff is
    sharpest on line-neutral / same-instruction-count variants; a variant that adds or removes
    instructions will renumber %values and show noisier (but still correct) diffs."""
    out = []
    for l in lines:
        if _DBGLINE.match(l):
            continue
        l = re.sub(r",?\s*!dbg !\d+", "", l)
        l = re.sub(r",?\s*!DIAssignID !\d+", "", l)
        l = re.sub(r"!\d+", "!N", l)
        l = l.rstrip()
        if l.strip():
            out.append(l)
    return out

def dump_for(variant_host, tag):
    local = os.path.join(cdir, f"_passdiff_{tag}.c")
    shutil.copyfile(variant_host, local)
    obj = V.cpath(os.path.join(cdir, f"_passdiff_{tag}.o"))
    argv = build_argv(local, obj)
    script = " ".join("'" + x.replace("'", "'\\''") + "'" for x in argv) + " 2>&1 || true\n"
    out = V.docker(script, V.SNAP).stdout
    os.remove(local)
    oh = os.path.join(cdir, f"_passdiff_{tag}.o")
    if os.path.exists(oh):
        os.remove(oh)
    # split into (header, body) sections, keeping only lines of the function dump
    secs, cur_h, cur_b = [], None, []
    for ln in out.splitlines():
        if HDR.match(ln):
            if cur_h is not None:
                secs.append((cur_h, norm(cur_b)))
            cur_h, cur_b = ln.strip(), []
        elif cur_h is not None:
            cur_b.append(ln)
    if cur_h is not None:
        secs.append((cur_h, norm(cur_b)))
    return secs, out

secs_a, raw_a = dump_for(var_a, "a")
if do_list:
    print(f"# passdiff {mod}.{fn}: {len(secs_a)} per-pass dumps for {os.path.relpath(var_a)} "
          f"({'print-changed' if use_changed else 'print-after-all'})")
    for h, _ in secs_a:
        print("  " + h)
    if not secs_a:
        print("  (no per-pass dumps captured -- check the flag form; raw tail:)")
        print("\n".join("    " + l for l in raw_a.splitlines()[-8:]))
    sys.exit(0)
secs_b, raw_b = dump_for(var_b, "b")

print(f"# passdiff {mod}.{fn}  ({'print-changed=diff' if use_changed else 'print-after-all'}, "
      f"filtered to {fn})")
print(f"A = {os.path.relpath(var_a)}   ({len(secs_a)} dumps)")
print(f"B = {os.path.relpath(var_b)}   ({len(secs_b)} dumps)")
if not secs_a or not secs_b:
    sys.exit("[passdiff] no per-pass dumps captured for one side; try without --changed, or "
             "`--list` to inspect, or check -filter-print-funcs scoping.")

# --at SUBSTR: jump to the first pass whose header contains SUBSTR and diff only that pass.
if at_pass:
    for k in range(min(len(secs_a), len(secs_b))):
        if at_pass.lower() in secs_a[k][0].lower():
            ha, ba = secs_a[k]; hb, bb = secs_b[k]
            print(f"\nAT pass #{k} matching '{at_pass}':")
            print(f"  A: {ha}")
            print(f"  B: {hb}")
            if ba == bb:
                print("  (identical at this pass)")
            else:
                for d in difflib.unified_diff(ba, bb, "A", "B", n=ctxN, lineterm=""):
                    print("  " + d)
            sys.exit(0)
    sys.exit(f"[passdiff] no pass header matched '{at_pass}' (use --list to see pass names)")

# Align by position; a pass-name mismatch at some index is itself the divergence (pipeline differs).
n = min(len(secs_a), len(secs_b))
first = None
for k in range(n):
    ha, ba = secs_a[k]; hb, bb = secs_b[k]
    if ha != hb:
        first = (k, "pass-sequence diverges", ha, hb, ba, bb); break
    if ba != bb:
        first = (k, "IR differs after this pass", ha, hb, ba, bb); break
if first is None:
    if len(secs_a) != len(secs_b):
        print(f"\nFirst {n} passes identical; the sequences then differ in length "
              f"({len(secs_a)} vs {len(secs_b)}) -- one variant runs extra passes. "
              f"Next A: {secs_a[n][0] if len(secs_a)>n else '(end)'} | "
              f"Next B: {secs_b[n][0] if len(secs_b)>n else '(end)'}")
    else:
        print("\nNo divergence: the two variants produce identical per-function dumps at every pass "
              "(their object code for this function is the same).")
    sys.exit(0)

k, why, ha, hb, ba, bb = first
print(f"\nFIRST DIVERGENCE at pass #{k}: {why}")
print(f"  A: {ha}")
print(f"  B: {hb}")
diff = list(difflib.unified_diff(ba, bb, "A", "B", n=ctxN, lineterm=""))
# trim to a readable window around the first change
print("  --- per-function dump diff (A vs B) ---")
shown = 0
for d in diff:
    print("  " + d)
    shown += 1
    if shown > 80:
        print("  ... (diff truncated; narrow with --context or inspect the .ll by hand)")
        break
PY
