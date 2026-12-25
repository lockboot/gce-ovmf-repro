#!/usr/bin/env python3
"""permute-fncmp: drive simonlindholm/decomp-permuter against our x86-64 PE image target.

decomp-permuter randomly permutes a C function and keeps changes that bring the compiled object closer
to a target. Stock it supports MIPS/PPC/ARM and scores a compiled .o against a target .o via asm-differ.
We wire it to OUR target instead:
  - COMPILE with the TU's exact single-TU command (the captured build flags, pinned clang in docker),
    by splicing the permuted function back into the real TU -- so the bytes are real (real attributes,
    real headers), not the sanitized AST the permuter reasons about.
  - SCORE with an fncmp-style relocated-bytes compare of the function against the IMAGE window
    (0 = byte-exact), using positional (register-visible) divergence as the gradient and own-size as a
    tiebreak -- NOT difflib (which reports phantom gains).
  - GATE every candidate with the behaviour oracle: strings + DEBUG arg lists unchanged (source level,
    in compile.sh) and the call-anchor sequence unchanged (object level, in the scorer); the function is
    the only thing that changes (we splice only it). Nothing is a fix until a real build + fncmp + cfgdiff
    + a hand faithfulness check confirm it.

decomp-permuter is vendored at work/build/vendor/decomp-permuter (pinned commit -- see README).

Usage:
  permute_fncmp.py setup   <MODULE> <FN> [--snap S]          # build the permuter work dir
  permute_fncmp.py run     <MODULE> <FN> [--snap S] [-j N] [--seed S] [--stop-on-zero]
  permute_fncmp.py compile <MODULE> <FN> <in.c> <out.o>      # (invoked by the generated compile.sh)
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import threading
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOTGUESS = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import variants as V  # noqa: E402

VENDOR = os.path.join(V.ROOT, "vendor", "decomp-permuter")
WORKROOT = os.path.join(V.ROOT, "out", "permute")

# ---- pycparser sanitization (proven to parse our EDK2 TUs) ----------------------------------------
_STUB_CPP = ["-D__attribute__(x)=", "-D__asm__(...)="]


def _strip_asm_stmts(src):
    """Remove GCC inline-asm statements `(__asm__|asm)[ volatile ](...);` -- including the
    `__asm__ volatile` form the `-D__asm__(...)=` stub misses. base.c is only pycparser's parse view
    (never compiled; the real build splices the target body into source.c), so blanking asm bodies in
    other functions is harmless and just lets the whole TU parse. Balanced-paren scan: asm argument
    lists nest parens (`"+r"(LI)`) but contain no `;`."""
    out, i, n = [], 0, len(src)
    pat = re.compile(r"\b(?:__asm__|asm)\b\s*(?:volatile|__volatile__)?\s*\(")
    while i < n:
        m = pat.search(src, i)
        if not m:
            out.append(src[i:]); break
        out.append(src[i:m.start()])
        j = V.match(src, m.end() - 1)        # matching ')'
        j = V.skip_ws(src, j + 1)
        if j < n and src[j] == ";":
            j += 1
        i = j                                 # drop the whole asm statement
    return "".join(out)


def _sanitize(src):
    src = re.sub(r"__builtin_(ms_)?va_list", "void *", src)
    src = re.sub(r"_Static_assert\s*\([^;]*\)\s*;", "", src)
    src = re.sub(r"\b(__restrict__|__restrict|restrict|__inline__|__inline)\b", "", src)
    src = _strip_asm_stmts(src)
    return src


def _xform_argv(meta, cdir, src_sub, out_sub, mode):
    """Munge the captured argv: swap the source, the -o, drop depfile flags, remap the DEBUG include.
    mode 'pp' -> preprocess (-E -P + stub cpp defs); mode 'c' -> compile to object."""
    argv, new, i = meta["argv"], [], 0
    while i < len(argv):
        a = argv[i]
        if a == "-o":
            new += ["-o", out_sub]; i += 2; continue
        if a == "-c":
            new += (["-E", "-P"] if mode == "pp" else ["-c"]); i += 1; continue
        if a == meta["src"]:
            new.append(src_sub); i += 1; continue
        if a.startswith(("-MMD", "-MD", "-MF", "-MT", "-MP")):
            i += 1; continue
        if a == "-I" + meta["debug_dir"]:
            new.append("-I" + V.cpath(os.path.join(cdir, "debug"))); i += 1; continue
        new.append(a); i += 1
    if mode == "pp":
        new[1:1] = _STUB_CPP
    return " ".join("'" + x.replace("'", "'\\''") + "'" for x in new)


# ---- behaviour oracle (source level) --------------------------------------------------------------
_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"' + r"|'(?:\\.|[^'\\])*'")


def _literals(text):
    return sorted(_LITERAL.findall(text))


def _call_arglists(text, callee):
    """Top-level arg lists of each `callee (...)` call (balanced-paren), normalised, in order. Used on
    the EXPANDED form to catch a DebugPrint-argument REORDER (changes which value prints at each %spec --
    behaviour) that the call-anchor check misses (same callee, same count)."""
    out, i, pat = [], 0, callee + " ("
    while True:
        j = text.find(pat, i)
        if j < 0:
            j = text.find(callee + "(", i)
            if j < 0:
                return out
            k = text.index("(", j)
        else:
            k = j + len(callee) + 1
        depth, p = 0, k
        while p < len(text):
            if text[p] == "(":
                depth += 1
            elif text[p] == ")":
                depth -= 1
                if depth == 0:
                    break
            p += 1
        inner, args, d, cur = text[k + 1:p], [], 0, ""
        for c in inner:
            if c in "([{":
                d += 1
            elif c in ")]}":
                d -= 1
            if c == "," and d == 0:
                args.append(cur.strip()); cur = ""
            else:
                cur += c
        args.append(cur.strip())
        out.append(args)
        i = p + 1


def _oracle_sig(fn_text):
    """Behaviour signature of a function's source: its string/char literals + each DebugPrint call's
    argument list. A behaviour-preserving permutation keeps both (printed output unchanged)."""
    return (_literals(fn_text), _call_arglists(fn_text, "DebugPrint"))


def _fn_text(src, fn):
    o, c = _body_span(src, fn)
    # back up to the signature start: the token before `fn (` ... walk back over the return-type run
    hs = src.rfind("\n", 0, src.rfind(fn, 0, o)) + 1
    return src[hs:c + 1], hs, c + 1


# ---- image window + baseline refs (loaded once for the scorer) ------------------------------------
def _load_refs(mod, fn, snap):
    """Returns dict: a_img, l_img, img_norm (image-window norm_listing), base_anchors, base_strings,
    base_dbgargs. Needs `make asmdiff MOD`."""
    import importlib.util as u
    sp = u.spec_from_file_location("fncmp", os.path.join(TOOLS, "fncmp.py"))
    F = u.module_from_spec(sp); sp.loader.exec_module(F)
    subprocess.run(["make", "-s", "asmdiff", f"MOD={mod}"], cwd=V.ROOT,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rr = F.compare(F.load_module(mod, snap), fn)
    if not (rr.get("A_img") and rr.get("L_img")):
        sys.exit(f"[permute-fncmp] cannot resolve image bounds for {mod}.{fn} ({rr.get('note')})")
    a_img, l_img = rr["A_img"], rr["L_img"]
    cdir = V.ctx_dir(mod, fn)
    tgt_efi = os.path.join(cdir, "tgt", f"{mod}.efi")
    img_bytes = V.strip_pad(V.pe_bytes(tgt_efi, a_img, l_img))
    ts = V.docker(f"llvm-objdump -d --no-show-raw-insn --start-address={a_img:#x} "
                  f"--stop-address={a_img + l_img:#x} {V.cpath(tgt_efi)}\n", snap).stdout
    img_norm = V.norm_listing(ts)
    # call-anchor baseline = OUR real build's callee sequence (the image is stripped -> no symbols, so
    # it can't supply one). A permutation that adds/drops/reorders a call diverges from this.
    basm = V.docker(f"llvm-objdump -d --no-show-raw-insn --disassemble-symbols={fn} "
                    f"{V.cpath(os.path.join(cdir, 'built.obj'))}\n", snap).stdout
    return dict(a_img=a_img, l_img=l_img, img_bytes=img_bytes, img_norm=img_norm,
                base_anchors=_anchor_seq_from_asm(basm))


_CALLSYM = re.compile(r"\bcallq?\s+0x[0-9a-f]+\s+<([^>+]+)")


def _anchor_seq_from_asm(asm_text):
    return [m.group(1) for m in (_CALLSYM.search(l) for l in asm_text.splitlines()) if m]


# ---- setup: build the permuter work dir -----------------------------------------------------------
def _def_open(text, fn):
    """Index of FN's definition opening brace `{`. Unlike V.function_span (which anchors the name to
    column 0, matching only the raw multi-line source signature), this finds the definition however it
    is laid out -- including pycparser's `RETURNTYPE fn(args)` single-line rendering. A definition is a
    `fn ( ... )` whose matched close-paren is followed (past whitespace) by `{`; a call ends in `;`."""
    for m in re.finditer(rf"\b{re.escape(fn)}\s*\(", text):
        cp = V.match(text, m.end() - 1)          # index of the matching ')'
        b = V.skip_ws(text, cp + 1)
        if b < len(text) and text[b] == "{":
            return b
    raise SystemExit(f"[permute-fncmp] no definition of {fn} found")


def _body_span(text, fn):
    """(open_brace_idx, close_brace_idx) of FN's outer body braces in `text` (absolute offsets).
    The BODY is text[open+1:close]."""
    o = _def_open(text, fn)
    depth, i = 0, o
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return o, i
        i += 1
    raise SystemExit(f"[permute-fncmp] cannot find body braces for {fn}")


def _canonical_source(base_c):
    """The exact C text decomp-permuter compiles for the UNMUTATED base: to_c(parse(preprocess)).
    Uses the vendored permuter's own parser + PatchedCGenerator so the rendering matches candidates."""
    dp = os.path.join(V.ROOT, "vendor", "decomp-permuter")
    sys.path.insert(0, dp)                         # repo root: `src` is a package (relative imports)
    from src.preprocess import preprocess
    from src import ast_util
    return ast_util.to_c(ast_util.parse_c(preprocess(base_c)))


# Faithful reshuffle operators: source variants a human might plausibly have written (statement/decl
# reordering, commutative-operand swap, branch reversal, a->b vs (*a).b, brace/formatting). These map
# to real source-level choices, so a byte improvement under them is a candidate RECONSTRUCTION.
_FAITHFUL_WEIGHTS = {
    "perm_reorder_stmts": 20,       # reorder independent statements (the common residual lever)
    "perm_commutative": 20,         # a+b <-> b+a operand order (e.g. ParseCsv's increment swap class)
    "perm_reorder_decls": 10,       # declaration order
    "perm_reverse_cond": 8,         # swap if/else branches with negated condition
    "perm_struct_ref": 5,           # a->b <-> (*a).b (both appear in real EDK2 source)
    "perm_compound_assignment": 5,  # x += 1 <-> x = x + 1
    "perm_ins_block": 3,            # add/remove braces (no codegen effect)
    "perm_sameline": 3,             # formatting only
}


def _base_operators():
    """All operator names in decomp-permuter's [base] weight profile (so we can zero every one not in
    the faithful keep-set -- merge_randomization_weights only honours keys present in the defaults)."""
    import re as _re
    txt = open(os.path.join(VENDOR, "default_weights.toml")).read()
    m = _re.search(r"(?ms)^\[base\]\s*(.*?)(?=^\[|\Z)", txt)
    body = m.group(1) if m else txt
    return sorted(set(_re.findall(r"(?m)^(perm_[a-z_]+)\s*=", body)))


def _weight_overrides(mode):
    """mode 'faithful' (default): zero every base operator, then set the faithful keep-set. mode 'hack':
    {} -> decomp-permuter's full defaults (ANY behaviour-preserving transform, incl. temp extraction /
    redundant stores / volatile). --hack output is labelled (ours) like a pin and only lands at byte-
    EXACT with the user's call (lane1)."""
    if mode == "hack":
        return {}
    ov = {op: 0 for op in _base_operators()}
    ov.update(_FAITHFUL_WEIGHTS)
    return ov


def _settings_toml(fn, mode):
    lines = [f'func_name = "{fn}"', 'compiler_type = "base"']
    ov = _weight_overrides(mode)
    if ov:
        lines.append("[weight_overrides]")
        lines += [f"{k} = {v}" for k, v in sorted(ov.items())]
    return "\n".join(lines) + "\n"


def cmd_setup(mod, fn, snap, mode="faithful"):
    """base.c = the fully-expanded, pycparser-sanitized TU (parser's view only). We never compile it;
    compile.sh splices only the permuted function BODY back into the real TU, so the real signature
    (EFIAPI/attributes/IN-OUT) stays intact (lane1's body-only splice). `mode` selects the operator
    profile: 'faithful' (default) or 'hack'."""
    meta = V.load_ctx(mod, fn, snap, None, False)
    cdir = V.ctx_dir(mod, fn)
    wd = os.path.join(WORKROOT, f"{mod}.{fn}")
    if os.path.isdir(wd):
        shutil.rmtree(wd)
    os.makedirs(wd)
    ppsub = V.cpath(os.path.join(wd, "pp.c"))
    cmd = _xform_argv(meta, cdir, V.cpath(os.path.join(cdir, "source.c")), ppsub, "pp")
    r = V.docker("set -e\n" + cmd + "\n", snap)
    pp = os.path.join(wd, "pp.c")
    if not os.path.exists(pp):
        sys.exit(f"[permute-fncmp setup] preprocess failed:\n{r.stderr[-400:]}")
    base_src = _sanitize(open(pp).read())
    base_c = os.path.join(wd, "base.c")
    open(base_c, "w").write(base_src)
    os.remove(pp)
    # Oracle baseline must be in the SAME rendering as every candidate: decomp-permuter compiles
    # `to_c(parse(preprocess(base.c)))`, not raw base.c, and pycparser's generator canonicalises
    # whitespace/parens (e.g. `(UINT8)*Ptr` -> `(UINT8)(*Ptr)`). So extract the baseline function from
    # that regenerated source -- then a pure reorder leaves the DebugPrint args textually identical
    # while a real behaviour change still shows up.
    bf, _, _ = _fn_text(_canonical_source(base_c), fn)
    open(os.path.join(wd, "base_orig.txt"), "w").write(bf)
    # compile.sh: decomp-permuter calls `bash compile.sh <in.c> -o <out.o>`
    csh = os.path.join(wd, "compile.sh")
    open(csh, "w").write(
        "#!/usr/bin/env bash\n"
        f'exec python3 {os.path.join(HERE, "permute_fncmp.py")!r} compile {mod} {fn} "$1" "$3"\n')
    os.chmod(csh, 0o755)
    open(os.path.join(wd, "settings.toml"), "w").write(_settings_toml(fn, mode))
    open(os.path.join(wd, "target.o"), "wb").write(b"")   # unused (FncmpScorer scores vs the image)
    print(f"[permute-fncmp] work dir: {wd} (weights: {mode})")
    return wd


# ---- compile: splice the permuted fn into the real TU + build (invoked by compile.sh) -------------
def _dbg(mod, fn, msg):
    """Append a diagnostic line (only when PFNC_DEBUG is set) -- compile.sh runs as a subprocess with
    stderr swallowed by decomp-permuter, so this is the only way to see why a candidate was rejected."""
    if not os.environ.get("PFNC_DEBUG"):
        return
    wd = os.path.join(WORKROOT, f"{mod}.{fn}")
    try:
        with open(os.path.join(wd, "_compile_dbg.log"), "a") as f:
            f.write(f"[{os.getpid()}] {msg}\n")
    except OSError:
        pass


def cmd_compile(mod, fn, in_c, out_o, snap=None):
    snap = snap or V.SNAP
    try:
        return _cmd_compile(mod, fn, in_c, out_o, snap)
    except SystemExit:
        raise
    except Exception as e:
        import traceback
        _dbg(mod, fn, "EXCEPTION cwd=%s\n%s" % (os.getcwd(), traceback.format_exc()))
        sys.exit(1)


def _cmd_compile(mod, fn, in_c, out_o, snap):
    meta = V.load_ctx(mod, fn, snap, None, False)
    cdir = V.ctx_dir(mod, fn)
    perm = open(in_c).read()
    try:
        perm_fn, _, _ = _fn_text(perm, fn)
    except Exception as e:
        _dbg(mod, fn, f"reject: _fn_text failed: {e!r}")
        sys.exit(1)                                   # can't find the function -> reject
    # SOURCE behaviour oracle: literals + DebugPrint arg lists unchanged vs the expanded baseline
    wd = os.path.join(WORKROOT, f"{mod}.{fn}")
    base_orig = os.path.join(wd, "base_orig.txt")
    if os.path.exists(base_orig):
        if _oracle_sig(perm_fn) != _oracle_sig(open(base_orig).read()):
            _dbg(mod, fn, "reject: behaviour oracle mismatch")
            sys.exit(1)                               # behaviour (printed output) changed -> reject
    # BODY-ONLY splice (lane1): replace the original function's body with the permuted body, keeping
    # the real signature (EFIAPI/IN-OUT/attributes) from source.c -- so the fully-expanded parser view
    # never corrupts the calling convention. The expanded body is valid C with the same literal line
    # numbers/strings, so an unmutated splice is byte-identical (verify with the roundtrip gate).
    po, pc = _body_span(perm, fn)
    perm_body = perm[po + 1:pc]
    base = open(os.path.join(cdir, "source.c"), newline="").read()
    eol = "\r\n" if "\r\n" in base else "\n"
    so, sc = _body_span(base, fn)
    spliced = base[:so + 1] + perm_body.replace("\r\n", "\n").replace("\n", eol) + base[sc:]
    # Per-call unique temp names: decomp-permuter runs many compile.sh workers concurrently (-j N), so
    # fixed paths would race (one worker reads a half-written .c / clobbers another's .o). Key off the
    # permuter's already-unique /tmp -o name plus our pid.
    os.makedirs(wd, exist_ok=True)
    tag = f"{os.path.basename(out_o)}.{os.getpid()}"
    local = os.path.join(wd, f"_spliced.{tag}.c")
    open(local, "w", newline="").write(spliced)
    # The permuter hands us a /tmp NamedTemporaryFile for -o, which is NOT mounted into the Docker
    # build container -- so build to a path under ROOT (mounted) and copy to out_o on the host.
    built = os.path.join(wd, f"_out.{tag}.o")
    if os.path.exists(built):
        os.remove(built)
    cc = V.compile_cmd(meta, V.cpath(local), V.cpath(built))
    r = V.docker("set -e\n" + cc + "\n", snap)
    ok = os.path.exists(built)
    if ok:
        shutil.copyfile(built, out_o)
    else:
        _dbg(mod, fn, "reject: docker build produced no object; rc=%s cwd=%s\nSTDERR:\n%s"
             % (getattr(r, "returncode", "?"), os.getcwd(), (getattr(r, "stderr", "") or "")[-1500:]))
    for p in (local, built):                          # don't leave temp spew in the work dir
        try:
            os.remove(p)
        except OSError:
            pass
    sys.exit(0 if ok else 1)


# ---- scorer (monkeypatched over decomp-permuter's Scorer) -----------------------------------------
class FncmpScorer:
    PENALTY_INF = 10 ** 9

    def __init__(self, target_o, **kw):   # same call site as decomp-permuter's Scorer; we ignore its kw
        self.mod = os.environ["PFNC_MOD"]
        self.fn = os.environ["PFNC_FN"]
        self.snap = os.environ.get("PFNC_SNAP", V.SNAP)
        self.refs = _load_refs(self.mod, self.fn, self.snap)

    def score(self, cand_o):
        if not cand_o or not os.path.exists(cand_o):
            return self.PENALTY_INF, ""
        try:
            body, mask, _ = V.elf_function(cand_o, self.fn)
        except SystemExit:
            return self.PENALTY_INF, ""
        img = self.refs["img_bytes"]
        # BYTE-EXACT (relocated-masked) -> score 0, which --stop-on-zero halts on
        if len(body) == len(img) and V.masked_equal(body, img, mask):
            return 0, hashlib.sha256(body).hexdigest()
        # cand_o is the permuter's /tmp object -- NOT mounted into the build container. Stage it under
        # the (mounted) work dir so the in-container llvm-objdump can actually read it (otherwise the
        # disasm is empty -> zero anchors -> false PENALTY_INF).
        wd = os.path.join(WORKROOT, f"{self.mod}.{self.fn}")
        staged = os.path.join(wd, f"_score.{os.getpid()}.{threading.get_ident()}.o")
        shutil.copyfile(cand_o, staged)
        try:
            asm = V.docker(f"llvm-objdump -d --no-show-raw-insn --disassemble-symbols={self.fn} "
                           f"{V.cpath(os.path.abspath(staged))}\n", self.snap).stdout
        finally:
            try:
                os.remove(staged)
            except OSError:
                pass
        # behaviour oracle (object level): the candidate's callee sequence must match our real build's
        # (a permutation that adds/drops/reorders a call is not behaviour-preserving)
        if _anchor_seq_from_asm(asm) != self.refs["base_anchors"]:
            return self.PENALTY_INF, hashlib.sha256(asm.encode()).hexdigest()
        v = V.norm_listing(asm)
        t = self.refs["img_norm"]
        dpos = sum(1 for a, b in zip(t, v) if a != b) + abs(len(t) - len(v))   # positional divergence
        dsize = abs(len(body) - len(img))
        score = dpos * 10 + dsize                      # gradient: divergence first, own-size tiebreak
        return score, hashlib.sha256(asm.encode()).hexdigest()


# ---- run: setup + monkeypatch + decomp-permuter main ----------------------------------------------
def cmd_run(mod, fn, snap, jobs, seed, stop_on_zero, mode="faithful"):
    # decomp-permuter needs toml/pycparser/Levenshtein (the workspace venv). Re-exec under the venv
    # python if they're not importable here. (compile.sh's `compile` subprocess uses the system python
    # + stdlib-only variants, so it does not need the venv.)
    # NB compare LITERAL paths, not realpath: the venv's python3 is a symlink to the system python3, so
    # realpath() makes them equal and the re-exec never fires. A sentinel prevents any re-exec loop.
    venv_py = os.path.join(V.ROOT, "vendor", "permvenv", "bin", "python3")
    if (os.path.exists(venv_py) and os.path.abspath(sys.executable) != os.path.abspath(venv_py)
            and not os.environ.get("PFNC_REEXEC")):
        os.environ["PFNC_REEXEC"] = "1"
        os.execv(venv_py, [venv_py, os.path.abspath(sys.argv[0])] + sys.argv[1:])
    wd = cmd_setup(mod, fn, snap, mode)
    os.environ["PFNC_MOD"] = mod
    os.environ["PFNC_FN"] = fn
    os.environ["PFNC_SNAP"] = snap
    sys.path.insert(0, VENDOR)
    import src.main as M
    M.Scorer = FncmpScorer                              # inject our image-target scorer
    argv = ["permuter.py", wd, "-j", str(jobs)]
    if seed:
        argv += ["--seed", seed]
    if stop_on_zero:
        argv.append("--stop-on-zero")
    sys.argv = argv
    print(f"[permute-fncmp] running decomp-permuter on {mod}.{fn} ({' '.join(argv[1:])})")
    M.main()


def main():
    ap = argparse.ArgumentParser(prog="permute-fncmp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("setup", "run", "compile"):
        p = sub.add_parser(c)
        p.add_argument("module"); p.add_argument("function")
        p.add_argument("--snap", default=V.SNAP)
        if c == "compile":
            p.add_argument("in_c"); p.add_argument("out_o")
        if c in ("run", "setup"):
            p.add_argument("--hack", action="store_true",
                           help="use decomp-permuter's full default operators (any behaviour-preserving "
                                "transform, incl. temp extraction / redundant stores / volatile); output "
                                "is (ours)-labelled and lands only at byte-EXACT with the user's call. "
                                "Default is the faithful-reshuffle profile.")
        if c == "run":
            p.add_argument("-j", "--jobs", type=int, default=2)
            p.add_argument("--seed", default=None)
            p.add_argument("--stop-on-zero", action="store_true")
    a = ap.parse_args()
    if a.cmd == "setup":
        cmd_setup(a.module, a.function, a.snap, "hack" if a.hack else "faithful")
    elif a.cmd == "compile":
        cmd_compile(a.module, a.function, a.in_c, a.out_o, a.snap)
    else:
        cmd_run(a.module, a.function, a.snap, a.jobs, a.seed, a.stop_on_zero,
                "hack" if a.hack else "faithful")


if __name__ == "__main__":
    main()
