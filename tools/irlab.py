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
import argparse, json, os, re, shlex, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import variants as V   # noqa: E402  (docker, SNAP, cpath, ctx_dir, elf_function, masked_equal, load_ctx)

VERIFIED_PASSES = ["branch-folder", "block-placement", "greedy", "stack-coloring"]


def _xform(meta, cdir, mode, src_sub, out, mir_fn=None, mir_pass=None, method="disable"):
    """Rewrite the captured argv for emit / cc / mir. Keeps every build flag; only swaps the output
    kind, the input path, the -o path, drops the make depfile flags, and remaps the DEBUG include.
    cc/mir `method`: "disable" = codegen-only on the emitted IR (`-Xclang -disable-llvm-passes`, no
    middle-end re-run); "reopt" = re-run the -Oz pipeline on the .ll (no disable flag). Neither is
    faithful for every function (disable can perturb a big function's pre-codegen scheduling; reopt can
    re-optimise a non-idempotent one), so the caller picks the one whose roundtrip is RAW-identical."""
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
        new += ["-Qunused-arguments"]            # -I flags are unused for a .ll input; silence -Werror
        if method == "disable":
            new += ["-Xclang", "-disable-llvm-passes"]
    if mode == "mir":
        pa = "-print-after-all" if mir_pass == "all" else f"-print-after={mir_pass}"
        new += ["-mllvm", pa, "-mllvm", f"-filter-print-funcs={mir_fn}"]
    return " ".join(shlex.quote(x) for x in new)


def _ctx(mod, func, recapture=False):
    meta = V.load_ctx(mod, func, V.SNAP, None, recapture)
    return meta, V.ctx_dir(mod, func)


def _emit_pristine(meta, cdir):
    """Emit the captured TU's optimised IR to <cdir>/opt.ll (the un-edited baseline)."""
    ll = os.path.join(cdir, "opt.ll")
    cmd = _xform(meta, cdir, "emit", V.cpath(os.path.join(cdir, "source.c")), V.cpath(ll))
    r = V.docker(f"set -e\n{cmd}\n", V.SNAP)
    if r.returncode or not os.path.exists(ll):
        sys.exit(f"[irlab] emit FAILED:\n{r.stdout}{r.stderr}")
    return ll


def faithful_method(meta, cdir, force=False):
    """Pick the cc `method` whose emit->cc roundtrip reproduces the real build's FN byte-for-byte, and
    cache it in <cdir>/method.txt. Tries "disable" then "reopt". Returns the method, or None if NEITHER
    is RAW-identical -- in which case the instrument is NOT trustworthy for this function and callers
    must refuse to report. This is the fidelity gate."""
    cache = os.path.join(cdir, "method.txt")
    if not force and os.path.exists(cache):
        m = open(cache).read().strip()
        return m or None
    fn = meta["function"]
    built = os.path.join(cdir, "built.obj")
    ll = _emit_pristine(meta, cdir)
    for m in ("disable", "reopt"):
        obj = os.path.join(cdir, f"rtchk_{m}.obj")
        cmd = _xform(meta, cdir, "cc", V.cpath(ll), V.cpath(obj), method=m)
        V.docker(f"set -e\n{cmd}\n", V.SNAP)
        if os.path.exists(obj):
            try:
                rb, _rm, _ = V.elf_function(obj, fn)
                bb, _bm, _ = V.elf_function(built, fn)
                if rb == bb:
                    open(cache, "w").write(m)
                    return m
            except SystemExit:
                pass
    open(cache, "w").write("")   # neither faithful
    return None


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


def _cc_to_obj(meta, cdir, ll_host, obj_host, method):
    cmd = _xform(meta, cdir, "cc", V.cpath(os.path.abspath(ll_host)), V.cpath(os.path.abspath(obj_host)), method=method)
    r = V.docker(f"set -e\n{cmd}\n", V.SNAP)
    if r.returncode or not os.path.exists(obj_host):
        sys.exit(f"[irlab cc] codegen FAILED:\n{r.stdout}{r.stderr}")
    return r


def _require_faithful(meta, cdir):
    """Hard gate: return the faithful cc method, or abort if the instrument isn't faithful for this fn."""
    m = faithful_method(meta, cdir)
    if m is None:
        sys.exit(f"[irlab] FIDELITY GATE FAILED for {meta['module']}.{meta['function']}: neither cc "
                 f"method (disable / reopt) reproduces the real build byte-for-byte, so codegen of an "
                 f"edited .ll cannot be trusted. Do NOT use irlab on this function. (This is the gate "
                 f"working: the instrument refuses to report unfaithful results.)")
    return m


def method_is_raw_faithful(meta, cdir, method):
    """Does `method`'s emit->cc roundtrip reproduce the real build's FN byte-for-byte? Used to gate
    `cc --mid`: forcing the middle-end re-run ("reopt") is only trustworthy where reopt is RAW-faithful."""
    fn = meta["function"]
    built = os.path.join(cdir, "built.obj")
    ll = _emit_pristine(meta, cdir)
    obj = os.path.join(cdir, f"rtchk_{method}.obj")
    cmd = _xform(meta, cdir, "cc", V.cpath(ll), V.cpath(obj), method=method)
    V.docker(f"set -e\n{cmd}\n", V.SNAP)
    if not os.path.exists(obj):
        return False
    try:
        rb, _, _ = V.elf_function(obj, fn)
        bb, _, _ = V.elf_function(built, fn)
        return rb == bb
    except SystemExit:
        return False


def _require_mid(meta, cdir):
    """Gate for `cc --mid`: force the -Oz middle end ("reopt") so weight/branch_weights edits in the IR
    are actually acted on, but ONLY where that re-run is RAW-faithful for this function; else abort."""
    if not method_is_raw_faithful(meta, cdir, "reopt"):
        sys.exit(f"[irlab cc --mid] reopt (middle-end re-run) is NOT RAW-faithful for "
                 f"{meta['module']}.{meta['function']}: re-running -Oz on the emitted IR does not "
                 f"reproduce the real build, so a middle-end (weight) experiment cannot be trusted here. "
                 f"Plain `cc` (codegen-only) is faithful for this function but ignores middle-end-only "
                 f"edits like branch_weights.")
    return "reopt"


def _compare(obj_host, built_obj, fn):
    rb, rm, _ = V.elf_function(obj_host, fn)
    bb, bm, _ = V.elf_function(built_obj, fn)
    raw = rb == bb
    masked = (len(rb) == len(bb)) and V.masked_equal(rb, bb, rm | bm)
    return raw, masked, len(rb), len(bb)


def _compare_image(meta, cdir, obj_host, fn, diff_out=None):
    """Compare the codegen'd FN against the IMAGE's bytes. Image bounds come from fncmp (prologue-resolved,
    authoritative) with the capture's estimated target_range only as a fallback. Byte-exactness uses the
    same masked metric as variants.py's gate and is meaningful only when the two are the same length;
    own-size Δ and BYTES are authoritative. sim/ndiff are normalized-text (difflib) and inflate under
    frame-size cascades (an extra spill shifts every rsp displacement), so read them as a hint only."""
    ts = te = None
    bounds_src = "capture target_range (estimated)"
    try:                                   # authoritative image bounds via fncmp (bounds wired in, (b))
        import importlib.util as _ilu
        _s = _ilu.spec_from_file_location("fncmp", os.path.join(HERE, "fncmp.py"))
        F = _ilu.module_from_spec(_s); _s.loader.exec_module(F)
        subprocess.run(["make", "-s", "asmdiff", f"MOD={meta['module']}"], cwd=V.ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _cwd = os.getcwd(); os.chdir(V.ROOT)          # fncmp resolves out/<snap> relative to cwd
        try:
            rr = F.compare(F.load_module(meta["module"], meta["snap"]), fn)
        finally:
            os.chdir(_cwd)
        if rr.get("A_img") and rr.get("L_img"):
            ts, te = rr["A_img"], rr["A_img"] + rr["L_img"]
            bounds_src = f"fncmp {rr['status']} (resolved {rr.get('note','')})"
    except Exception as e:                 # fall back to the capture's estimate
        bounds_src = f"capture target_range (fncmp bounds failed: {e})"
    if ts is None:
        tr = meta.get("target_range")
        if not tr:
            sys.exit(f"[irlab cc --vs-image] no image bounds for {meta['module']}.{fn} (fncmp failed and "
                     f"no capture target_range); run `make asmdiff MOD={meta['module']}` or re-capture")
        ts, te = tr
    t_efi = V.cpath(os.path.join(cdir, "tgt", f"{meta['module']}.efi"))
    cobj = V.cpath(os.path.abspath(obj_host))
    script = (f"llvm-objdump -d --no-show-raw-insn --disassemble-symbols={fn} {cobj}\n"
              f"echo @@IRLAB_SPLIT@@\n"
              f"llvm-objdump -d --no-show-raw-insn --start-address={ts:#x} --stop-address={te:#x} {t_efi}\n")
    r = V.docker(script, V.SNAP)
    if "@@IRLAB_SPLIT@@" not in r.stdout:
        sys.exit(f"[irlab cc --vs-image] disassembly failed:\n{r.stdout}{r.stderr}")
    v_s, t_s = r.stdout.split("@@IRLAB_SPLIT@@", 1)
    v_n, t_n = V.norm_listing(v_s), V.norm_listing(t_s)
    body, mask, _ = V.elf_function(obj_host, fn)
    tgt_bytes = V.strip_pad(V.pe_bytes(os.path.join(cdir, "tgt", f"{meta['module']}.efi"), ts, te - ts))
    import difflib
    sm = difflib.SequenceMatcher(None, t_n, v_n, autojunk=False)
    st = {
        "bytes": (len(body) == len(tgt_bytes)) and V.masked_equal(body, tgt_bytes, mask),
        "insn": t_n == v_n,
        "sim": sm.ratio(),
        "ndiff": sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"),
        "size": len(body), "tsize": len(tgt_bytes), "bounds": bounds_src,
    }
    if diff_out:
        open(diff_out, "w").write("\n".join(difflib.unified_diff(t_n, v_n, "image", "irlab", n=2, lineterm="")) + "\n")
    return st


def cmd_cc(a):
    meta, cdir = _ctx(a.module, a.function)
    if getattr(a, "mid", False):
        method = _require_mid(meta, cdir)    # force the -Oz middle end (weight experiments), gated on reopt
    else:
        method = _require_faithful(meta, cdir)   # HARD GATE: aborts if neither cc method reproduces the build
    obj = os.path.join(cdir, "irlab.obj")
    _cc_to_obj(meta, cdir, a.ll, obj, method)
    fn = a.fn or a.function
    llname = os.path.relpath(a.ll, V.ROOT) if os.path.abspath(a.ll).startswith(V.ROOT) else a.ll
    if a.vs_image:
        st = _compare_image(meta, cdir, obj, fn, diff_out=os.path.join(cdir, "vs-image.diff"))
        dsize = st["size"] - st["tsize"]
        print(f"[irlab cc --vs-image; cc method={method}] {a.module}.{fn}: {llname} -> {fn}  "
              f"own-size {st['size']}B vs image {st['tsize']}B (Δ {'+' if dsize >= 0 else '-'}{abs(dsize):#x})  "
              f"BYTES={'EXACT' if st['bytes'] else 'DIFF'}  INSN={'EXACT' if st['insn'] else 'DIFF'}  "
              f"sim={st['sim']:.3f}  ndiff={st['ndiff']}")
        print(f"  image bounds: {st['bounds']}")
        print(f"  sim/ndiff are normalized-text (difflib) and inflate under frame-size cascades; "
              f"own-size Δ and BYTES are authoritative")
        print(f"  divergence diff: {os.path.relpath(os.path.join(cdir, 'vs-image.diff'), V.ROOT)}")
        sys.exit(0 if st["bytes"] else 1)
    raw, masked, rl, bl = _compare(obj, os.path.join(cdir, "built.obj"), fn)
    print(f"[irlab cc method={method}] {a.module}.{fn}: {llname} -> {fn} {rl}B (build {bl}B)  "
          f"RAW={'EXACT' if raw else 'DIFF'}  MASKED={'EXACT' if masked else 'DIFF'}")
    sys.exit(0 if raw else 1)


def cmd_roundtrip(a):
    meta, cdir = _ctx(a.module, a.function, a.recapture)
    method = faithful_method(meta, cdir, force=a.recapture)
    if method is None:
        print(f"[irlab roundtrip] {a.module}.{a.function}: FAITHFUL=NO -- neither cc method (disable/reopt) "
              f"reproduces the real build; do NOT use irlab on this function.")
        sys.exit(2)
    ll = _emit_pristine(meta, cdir)
    obj = os.path.join(cdir, "irlab.obj")
    _cc_to_obj(meta, cdir, ll, obj, method)   # the chosen (faithful) method
    fns = [a.function] + ([s for s in a.also.split(",") if s] if a.also else [])
    built = os.path.join(cdir, "built.obj")
    allok = True
    print(f"[irlab roundtrip] {a.module} TU {os.path.basename(meta['src'])}  (emit -> cc, method={method} "
          f"-- chosen because its roundtrip is RAW-identical for {a.function}):")
    for fn in fns:
        try:
            raw, masked, rl, bl = _compare(obj, built, fn)
        except SystemExit as e:
            print(f"  {fn:34} {e}"); allok &= (fn != a.function); continue
        allok &= raw or fn != a.function   # gate on the primary fn; siblings may need their own method
        flag = "" if raw else ("  <- not RAW under this method (a sibling may need its own)" if fn != a.function else " !!")
        print(f"  {fn:34} {rl:5}B  RAW={'EXACT' if raw else 'DIFF'}  MASKED={'EXACT' if masked else 'DIFF'}{flag}")
    print(f"[irlab roundtrip] FAITHFUL={'YES (method=' + method + ')' if allok else 'NO -- instrument not trustworthy'}")
    sys.exit(0 if allok else 2)


def cmd_mir(a):
    meta, cdir = _ctx(a.module, a.function)
    method = _require_faithful(meta, cdir)
    fn = a.fn or a.function
    cmd = _xform(meta, cdir, "mir", V.cpath(os.path.abspath(a.ll)), "/dev/null", mir_fn=fn, mir_pass=a.after, method=method)
    r = V.docker(cmd + " 2>&1\n", V.SNAP)
    out = r.stdout or r.stderr
    if f"print-after={a.after}" not in cmd and a.after != "all":
        pass
    if not out.strip():
        sys.exit(f"[irlab mir] no MIR for {fn} after '{a.after}' -- check the pass name (irlab passes)")
    sys.stdout.write(out)


def rename_function_ll(text, fn, prefix="_r"):
    """Rename every unnamed numbered SSA value and block label inside @fn to a named identifier, and
    give the (unnamed) entry block an explicit label. LLVM's "unnamed values must appear in ascending
    numeric order" rule only binds UNNAMED values, so once every value in the function is named a lane
    can reorder phi incomings / instruction lines freely without tripping the verifier. The transform
    is codegen-byte-neutral (names don't reach the object) -- cmd_name verifies that by default.
    Scoped to the one function's span so it can't corrupt sibling functions. Returns (new_text, stats)."""
    mdef = re.search(r'^define\b[^\n]*@' + re.escape(fn) + r'\(', text, re.M)
    if not mdef:
        sys.exit(f"[irlab name] function @{fn} not found in the .ll")
    start = mdef.start()
    mend = re.search(r'^\}', text[mdef.end():], re.M)
    if not mend:
        sys.exit(f"[irlab name] no closing brace for @{fn}")
    end = mdef.end() + mend.end()
    span = text[start:end]
    hdr_end = span.index("{") + 1
    header, body = span[:hdr_end], span[hdr_end:]
    if re.search(r'%' + re.escape(prefix) + r'\d', span):
        sys.exit(f"[irlab name] prefix {prefix!r} already appears in @{fn}; choose another with --prefix")
    labeled = set(int(m.group(1)) for m in re.finditer(r'^\s*(\d+):', body, re.M))
    defined = set(int(m.group(1)) for m in re.finditer(r'%(\d+)\s*=', span))
    referenced = set(int(m.group(1)) for m in re.finditer(r'%(\d+)\b', span))
    params = set(int(m.group(1)) for m in re.finditer(r'%(\d+)\b', header))
    entry = referenced - labeled - defined - params   # referenced but no label/def/param => entry block
    nm = lambda n: f"{prefix}{n}"
    header2 = re.sub(r'%(\d+)\b', lambda m: '%' + nm(int(m.group(1))), header)
    body2 = re.sub(r'%(\d+)\b', lambda m: '%' + nm(int(m.group(1))), body)
    body2 = re.sub(r'^(\s*)(\d+):', lambda m: m.group(1) + nm(int(m.group(2))) + ':', body2, flags=re.M)
    if len(entry) == 1:
        body2 = "\n" + nm(next(iter(entry))) + ":\n" + body2.lstrip("\n")
    elif len(entry) > 1:
        sys.exit(f"[irlab name] ambiguous entry-block ids {sorted(entry)} in @{fn}")
    new_span = header2 + body2
    return text[:start] + new_span + text[end:], dict(labeled=len(labeled), defined=len(defined),
                                                       params=sorted(params), entry=sorted(entry))


def cmd_name(a):
    meta, cdir = _ctx(a.module, a.function)
    fn = a.fn or a.function
    text = open(a.ll).read()
    out, stats = rename_function_ll(text, fn, a.prefix)
    out_host = os.path.abspath(a.out or os.path.join(cdir, "named.ll"))
    open(out_host, "w").write(out)
    rel = os.path.relpath(out_host, V.ROOT) if out_host.startswith(V.ROOT) else out_host
    print(f"[irlab name] {a.module}.{fn}: named {stats['defined']} values, {stats['labeled']} labels, "
          f"params {stats['params']}, entry {stats['entry']} -> {rel}", file=sys.stderr)
    if not a.no_verify:
        method = faithful_method(meta, cdir)   # same gate as cc: refuse if no faithful method
        if method is None:
            sys.exit(f"[irlab name] FIDELITY GATE: no faithful cc method for {a.module}.{fn}; cannot "
                     f"verify byte-neutrality. Re-check the function before editing the named .ll.")
        oo, no = os.path.join(cdir, "name_orig.obj"), os.path.join(cdir, "name_named.obj")
        _cc_to_obj(meta, cdir, a.ll, oo, method)
        _cc_to_obj(meta, cdir, out_host, no, method)
        rb, _, _ = V.elf_function(no, fn)
        ob, _, _ = V.elf_function(oo, fn)
        for f in (oo, no):
            try: os.remove(f)
            except OSError: pass
        ok = rb == ob
        print(f"[irlab name] byte-neutral check (cc method={method}): orig={len(ob)}B named={len(rb)}B  "
              f"{'EXACT -- safe to reorder in the named .ll' if ok else 'DIFF !! naming changed codegen; DO NOT use'}")
        sys.exit(0 if ok else 1)
    print(rel)


def cmd_passes(a):
    print("verified -print-after pass names on the pinned clang:")
    for p in VERIFIED_PASSES:
        print(f"  {p}")
    print("  all           (-> -print-after-all; every pass, filtered to the function)")
    print("any other LLVM codegen pass -print-after key is accepted but unverified.")


def main():
    ap = argparse.ArgumentParser(prog="irlab", description="IR lab: emit optimised IR, codegen it faithfully, dump MIR.")
    ap.add_argument("--root", help="workspace root (default: walk up from the cwd); overrides the script "
                                   "location so running another lane's irlab compiles THIS tree, not theirs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit"); e.add_argument("module"); e.add_argument("function")
    e.add_argument("--out"); e.add_argument("--recapture", action="store_true"); e.set_defaults(handler=cmd_emit)
    c = sub.add_parser("cc"); c.add_argument("module"); c.add_argument("function"); c.add_argument("ll")
    c.add_argument("--fn"); c.add_argument("--vs-image", action="store_true",
                   help="compare FN against the IMAGE bytes (provisional rrdiff anchoring) instead of our build")
    c.add_argument("--mid", "--reopt", dest="mid", action="store_true",
                   help="run the -Oz MIDDLE END on the edited IR (reopt) so middle-end-only edits like "
                        "branch_weights take effect; gated on reopt being RAW-faithful for this function")
    c.set_defaults(handler=cmd_cc)
    r = sub.add_parser("roundtrip"); r.add_argument("module"); r.add_argument("function")
    r.add_argument("--also", default=""); r.add_argument("--recapture", action="store_true"); r.set_defaults(handler=cmd_roundtrip)
    m = sub.add_parser("mir"); m.add_argument("module"); m.add_argument("function"); m.add_argument("ll")
    m.add_argument("--after", required=True); m.add_argument("--fn"); m.set_defaults(handler=cmd_mir)
    n = sub.add_parser("name", help="rename unnamed numbered IR values in FN to named ones so phis/insns "
                                     "can be reordered freely; verifies the rename is codegen-byte-neutral")
    n.add_argument("module"); n.add_argument("function"); n.add_argument("ll")
    n.add_argument("--fn"); n.add_argument("--out"); n.add_argument("--prefix", default="_r")
    n.add_argument("--no-verify", action="store_true", help="skip the byte-neutral cc check")
    n.set_defaults(handler=cmd_name)
    p = sub.add_parser("passes"); p.set_defaults(handler=cmd_passes)
    a = ap.parse_args()
    if getattr(a, "root", None):
        V.set_root(a.root)          # irlab compiles via V.ROOT, so override there
    V.tree_banner()                 # print the tree (path + edk2 HEAD) every run, for provenance
    a.handler(a)


if __name__ == "__main__":
    main()
