#!/usr/bin/env python3
"""irlab -- separate "which IR produces the image's bytes" from "which source produces that IR".

Analysis instrument only: the build image, the pinned clang, and the EXACT per-TU compile flags are
unchanged (recovered via variants.py's capture); fixes are still plain source edits. Read-only on edk2.
It splits the single `clang -Oz -c FILE.c` into two faithful halves so a lane can hand-edit the
optimised IR and find the minimal IR change that yields the target's bytes, then map it back to source.

  irlab emit  <Module> <Function> [--out X.ll] [--recapture]
      Emit the TU's optimised LLVM IR with the exact captured flags: `clang <flags> -Oz -S -emit-llvm`.
      This is the post-middle-end module the backend receives (what codegen sees). Default: <ctx>/opt.ll.

  irlab cc    <Module> <Function> <X.ll> [--fn FN]
      Codegen X.ll to an object WITHOUT re-optimising, then extract FN's bytes and masked-compare to
      the real build's object. Command: `clang <flags> -Oz -c X.ll -Xclang -disable-llvm-passes
      -Qunused-arguments`. --fn defaults to <Function>; any symbol in the TU works.

  irlab roundtrip <Module> <Function> [--also FN,FN,...] [--recapture]
      emit -> cc -> compare <Function> (and --also siblings) to the real build's object, RAW and MASKED.
      THE FAITHFULNESS GATE: RAW-identical means emit|cc reproduces the real build byte-for-byte, so the
      emitted .ll is a trustworthy substrate for hand-editing. If any function is not RAW-identical the
      instrument is NOT faithful for that TU -- stop and report, do not trust IR edits.

  irlab mir   <Module> <Function> <X.ll> --after PASS [--fn FN]
      Dump MIR for FN after a codegen pass, for diagnosis only:
      `clang <flags> -Oz -c X.ll -Xclang -disable-llvm-passes -mllvm -print-after=PASS
       -mllvm -filter-print-funcs=FN` (object discarded). Verified PASS names on the pinned clang:
      branch-folder, block-placement, greedy, stack-coloring (any -print-after key is accepted;
      `--after all` maps to -print-after-all). Use `irlab passes` for the checked list.

Why codegen-only on cc (-Xclang -disable-llvm-passes): re-running the -Oz middle-end on already-optimised
IR is not perfectly idempotent -- ReadFileToNewBuffer's object diverged under a plain `clang -Oz -c
X.ll`, while 10 siblings in the same TU did not. Disabling the opt re-run runs codegen alone on the
emitted IR and is RAW-identical for every function tested (the whole FallbackEmulationLib.c TU, 11/11).

Keyed by <Module> <Function> because the exact flags and the reference object are per-TU and recovered
by variants.capture (which resolves the TU that defines <Function>). FILE.c is that captured TU source
(<ctx>/source.c); X.ll is the emit output a lane may hand-edit. clang is /opt/clang (pinned); llc/opt
are not in the toolchain, so codegen uses clang.
"""
import argparse, json, os, shlex, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import variants as V   # noqa: E402  (docker, SNAP, cpath, ctx_dir, elf_function, masked_equal, load_ctx)

VERIFIED_PASSES = ["branch-folder", "block-placement", "greedy", "stack-coloring"]


def _xform(meta, cdir, mode, src_sub, out, mir_fn=None, mir_pass=None):
    """Rewrite the captured argv for emit / cc / mir. Keeps every build flag; only swaps the output
    kind, the input path, the -o path, drops the make depfile flags, and remaps the DEBUG include."""
    argv = meta["argv"]
    new, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == "-o":
            new += ["-o", out]; i += 2; continue
        if a == "-c":
            new += (["-S", "-emit-llvm"] if mode == "emit" else ["-c"]); i += 1; continue
        if a == meta["src"]:
            new.append(src_sub); i += 1; continue
        if a.startswith(("-MMD", "-MD", "-MF", "-MT", "-MP")):
            i += 1; continue
        if a == "-I" + meta["debug_dir"]:
            new.append("-I" + V.cpath(os.path.join(cdir, "debug"))); i += 1; continue
        new.append(a); i += 1
    if mode in ("cc", "mir"):
        # codegen-only on the emitted IR: no middle-end re-run, silence now-unused preprocessor flags
        new += ["-Xclang", "-disable-llvm-passes", "-Qunused-arguments"]
    if mode == "mir":
        pa = "-print-after-all" if mir_pass == "all" else f"-print-after={mir_pass}"
        new += ["-mllvm", pa, "-mllvm", f"-filter-print-funcs={mir_fn}"]
    return " ".join(shlex.quote(x) for x in new)


def _ctx(mod, func, recapture=False):
    meta = V.load_ctx(mod, func, V.SNAP, None, recapture)
    return meta, V.ctx_dir(mod, func)


def cmd_emit(a):
    meta, cdir = _ctx(a.module, a.function, a.recapture)
    out_host = a.out or os.path.join(cdir, "opt.ll")
    out_host = os.path.abspath(out_host)
    src_c = V.cpath(os.path.join(cdir, "source.c"))
    cmd = _xform(meta, cdir, "emit", src_c, V.cpath(out_host))
    r = V.docker(f"set -e\n{cmd}\n", V.SNAP)
    if r.returncode or not os.path.exists(out_host):
        sys.exit(f"[irlab emit] FAILED:\n{r.stdout}{r.stderr}")
    print(f"[irlab emit] {a.module}.{a.function}: {os.path.relpath(meta['src'], V.WS)} -> "
          f"{os.path.relpath(out_host, V.ROOT)} ({os.path.getsize(out_host)} bytes IR)", file=sys.stderr)
    print(out_host)


def _cc_to_obj(meta, cdir, ll_host, obj_host):
    cmd = _xform(meta, cdir, "cc", V.cpath(os.path.abspath(ll_host)), V.cpath(os.path.abspath(obj_host)))
    r = V.docker(f"set -e\n{cmd}\n", V.SNAP)
    if r.returncode or not os.path.exists(obj_host):
        sys.exit(f"[irlab cc] codegen FAILED:\n{r.stdout}{r.stderr}")
    return r


def _compare(obj_host, built_obj, fn):
    rb, rm, _ = V.elf_function(obj_host, fn)
    bb, bm, _ = V.elf_function(built_obj, fn)
    raw = rb == bb
    masked = (len(rb) == len(bb)) and V.masked_equal(rb, bb, rm | bm)
    return raw, masked, len(rb), len(bb)


def cmd_cc(a):
    meta, cdir = _ctx(a.module, a.function)
    obj = os.path.join(cdir, "irlab.obj")
    _cc_to_obj(meta, cdir, a.ll, obj)
    fn = a.fn or a.function
    raw, masked, rl, bl = _compare(obj, os.path.join(cdir, "built.obj"), fn)
    print(f"[irlab cc] {a.module}.{fn}: {os.path.relpath(a.ll, V.ROOT) if a.ll.startswith(V.ROOT) else a.ll} "
          f"-> {fn} {rl}B (build {bl}B)  RAW={'EXACT' if raw else 'DIFF'}  MASKED={'EXACT' if masked else 'DIFF'}")
    sys.exit(0 if raw else 1)


def cmd_roundtrip(a):
    meta, cdir = _ctx(a.module, a.function, a.recapture)
    ll = os.path.join(cdir, "opt.ll")
    cmd = _xform(meta, cdir, "emit", V.cpath(os.path.join(cdir, "source.c")), V.cpath(ll))
    obj = os.path.join(cdir, "irlab.obj")
    cc = _xform(meta, cdir, "cc", V.cpath(ll), V.cpath(obj))
    r = V.docker(f"set -e\n{cmd}\n{cc}\n", V.SNAP)
    if r.returncode or not os.path.exists(obj):
        sys.exit(f"[irlab roundtrip] FAILED:\n{r.stdout}{r.stderr}")
    fns = [a.function] + ([s for s in a.also.split(",") if s] if a.also else [])
    built = os.path.join(cdir, "built.obj")
    allok = True
    print(f"[irlab roundtrip] {a.module} TU {os.path.basename(meta['src'])} (emit -> cc, codegen-only):")
    for fn in fns:
        try:
            raw, masked, rl, bl = _compare(obj, built, fn)
        except SystemExit as e:
            print(f"  {fn:34} {e}"); allok = False; continue
        allok &= raw
        print(f"  {fn:34} {rl:5}B  RAW={'EXACT' if raw else 'DIFF !!'}  MASKED={'EXACT' if masked else 'DIFF'}")
    print(f"[irlab roundtrip] FAITHFUL={'YES' if allok else 'NO -- instrument not trustworthy for this TU'}")
    sys.exit(0 if allok else 2)


def cmd_mir(a):
    meta, cdir = _ctx(a.module, a.function)
    fn = a.fn or a.function
    cmd = _xform(meta, cdir, "mir", V.cpath(os.path.abspath(a.ll)), "/dev/null", mir_fn=fn, mir_pass=a.after)
    r = V.docker(cmd + " 2>&1\n", V.SNAP)
    out = r.stdout or r.stderr
    if f"print-after={a.after}" not in cmd and a.after != "all":
        pass
    if not out.strip():
        sys.exit(f"[irlab mir] no MIR for {fn} after '{a.after}' -- check the pass name (irlab passes)")
    sys.stdout.write(out)


def cmd_passes(a):
    print("verified -print-after pass names on the pinned clang:")
    for p in VERIFIED_PASSES:
        print(f"  {p}")
    print("  all           (-> -print-after-all; every pass, filtered to the function)")
    print("any other LLVM codegen pass -print-after key is accepted but unverified.")


def main():
    ap = argparse.ArgumentParser(prog="irlab", description="IR lab: emit optimised IR, codegen it faithfully, dump MIR.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit"); e.add_argument("module"); e.add_argument("function")
    e.add_argument("--out"); e.add_argument("--recapture", action="store_true"); e.set_defaults(handler=cmd_emit)
    c = sub.add_parser("cc"); c.add_argument("module"); c.add_argument("function"); c.add_argument("ll")
    c.add_argument("--fn"); c.set_defaults(handler=cmd_cc)
    r = sub.add_parser("roundtrip"); r.add_argument("module"); r.add_argument("function")
    r.add_argument("--also", default=""); r.add_argument("--recapture", action="store_true"); r.set_defaults(handler=cmd_roundtrip)
    m = sub.add_parser("mir"); m.add_argument("module"); m.add_argument("function"); m.add_argument("ll")
    m.add_argument("--after", required=True); m.add_argument("--fn"); m.set_defaults(handler=cmd_mir)
    p = sub.add_parser("passes"); p.set_defaults(handler=cmd_passes)
    a = ap.parse_args()
    a.handler(a)


if __name__ == "__main__":
    main()
