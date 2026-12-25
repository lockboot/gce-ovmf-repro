#!/usr/bin/env bash
#
# cvise-fncmp.sh  --  a cvise interestingness test for an fncmp-guided, line-neutral,
# behaviour-preserving mutation search of ONE function toward the image.
#
# cvise reduces/mutates a C file and keeps every change for which this script exits 0 ("interesting").
# Here "interesting" means the candidate is a STRICTLY-OR-EQUALLY-GOOD, behaviour-preserving variant of
# the target function:
#   1. only the target function's BODY changed (text before/after the function is byte-identical to the
#      baseline) -- so the search stays scoped to the one function;
#   2. the behaviour tokens that must survive are still present in the body (e.g. the PcdGet/DEBUG/return
#      calls that define what the function does);
#   3. the target function still COMPILES single-TU with the pinned clang and the captured build flags;
#   4. its call/string ANCHOR SEQUENCE is byte-for-byte the baseline's -- same callees in the same order,
#      no call added/removed/reordered (the single-TU, stateless stand-in for cfgdiff reachability; run
#      the full cfgdiff on a winner before trusting it);
#   5. it is no WORSE than the thresholds against the image: |own-size delta| <= CVF_MAX_DSIZE and
#      divergent-instruction count <= CVF_MAX_DIV (default: the baseline's own numbers, so the search can
#      only hold or improve).
# All five must hold. The compile + image compare reuse variants.py (single-TU, NOT `make build`), so it
# is fast enough for cvise's inner loop, and STATELESS (unique scratch per run) so cvise may parallelise.
#
# Driver env (export before running `cvise cvise-fncmp.sh <file>`):
#   CVF_MODULE, CVF_FN      required: the module and target function.
#   CVF_BASELINE            required: path to the ORIGINAL TU (for the outside-function + anchor baseline).
#   CVF_FILE                candidate filename cvise presents in CWD (default: basename of CVF_BASELINE).
#   CVF_TOKENS              comma-separated substrings that must remain in the function body.
#   CVF_MAX_DSIZE           own-size |delta| ceiling (default: baseline's |delta|).
#   CVF_MAX_DIV             divergent-count ceiling (default: baseline's divergent count).
#   CVF_SNAP                pinned snapshot (default: the repo's SNAP).
#   CVF_VS_REQUIRE          regex the CANDIDATE's disassembly MUST match (cvise needs the start
#                           interesting, so this can only require a pattern the baseline already has).
#   CVF_VS_FORBID           regex the CANDIDATE's disassembly must NOT match (block a regression shape).
# The driver computes the baseline numbers once and exports CVF_MAX_* ; see --selftest below.
#
# Run modes:
#   cvise-fncmp.sh                 # cvise calls it: reads $CVF_FILE in CWD, exits 0/1 (quiet).
#   cvise-fncmp.sh --verdict FILE  # print the verdict for FILE (compile ok? dsize, div, anchors, tokens).
#   cvise-fncmp.sh --selftest      # compute the baseline numbers and echo the CVF_MAX_* to export.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export CVF_INVOKE_CWD="$PWD"        # cvise runs us in its temp dir holding the candidate; remember it
                                    # BEFORE cd, so the python can read the candidate from there
cd "$HERE/.."                      # ROOT = work/build (variants.py expects to run here)
exec python3 - "$@" <<'PY'
import sys, os, re, shutil, tempfile
sys.path.insert(0, "tools")
import variants as V

mode = "cvise"
arg = None
if len(sys.argv) > 1 and sys.argv[1] in ("--verdict", "--selftest"):
    mode = sys.argv[1][2:]
    arg = sys.argv[2] if len(sys.argv) > 2 else None

MOD = os.environ.get("CVF_MODULE"); FN = os.environ.get("CVF_FN")
BASE = os.environ.get("CVF_BASELINE")
SNAP = os.environ.get("CVF_SNAP", V.SNAP)
if not (MOD and FN and BASE):
    sys.exit("cvise-fncmp: set CVF_MODULE, CVF_FN, CVF_BASELINE (see header)")
FILE = os.environ.get("CVF_FILE", os.path.basename(BASE))
TOKENS = [t for t in os.environ.get("CVF_TOKENS", "").split(",") if t]

meta = V.load_ctx(MOD, FN, SNAP, None, False)
cdir = V.ctx_dir(MOD, FN)

def image_window():
    """Authoritative image bounds [TS,TE). Uses CVF_IMG_START/CVF_IMG_LEN from the env if the driver
    baked them in (fast path for cvise's inner loop); else resolves them once via fncmp (prologue-
    resolved, needs `make asmdiff MOD=<MOD>`). The capture's meta['target_range'] is only an ESTIMATE
    (off by ~0x10 on some functions), so it is a last-resort fallback."""
    s, l = os.environ.get("CVF_IMG_START"), os.environ.get("CVF_IMG_LEN")
    if s and l:
        return int(s, 0), int(s, 0) + int(l, 0)
    try:
        import importlib.util as _u
        sp = _u.spec_from_file_location("fncmp", "tools/fncmp.py")
        F = _u.module_from_spec(sp); sp.loader.exec_module(F)
        rr = F.compare(F.load_module(MOD, SNAP), FN)
        if rr.get("A_img") and rr.get("L_img"):
            return rr["A_img"], rr["A_img"] + rr["L_img"]
    except Exception:
        pass
    if meta.get("target_range"):
        return meta["target_range"]
    sys.exit(f"cvise-fncmp: cannot resolve image bounds for {MOD}.{FN}; run `make asmdiff MOD={MOD}` "
             f"then `cvise-fncmp.sh --selftest` to bake CVF_IMG_START/CVF_IMG_LEN")

TS, TE = image_window()


def fn_span(text):
    """(start,end) byte offsets of the target function's definition body in `text`, by finding the
    signature line with FN( and brace-matching. None if not found."""
    m = re.search(r"\b" + re.escape(FN) + r"\s*\(", text)
    if not m:
        return None
    b = text.find("{", m.end())
    if b < 0:
        return None
    depth, i = 0, b
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return (m.start(), i + 1)
        i += 1
    return None


def outside_unchanged(cand_text, base_text):
    sa, sb = fn_span(cand_text), fn_span(base_text)
    if not sa or not sb:
        return False
    return cand_text[:sa[0]] == base_text[:sb[0]] and cand_text[sa[1]:] == base_text[sb[1]:]


def body(text):
    s = fn_span(text)
    return text[s[0]:s[1]] if s else ""


def compile_and_measure(cand_path):
    """Compile the candidate TU single-TU with the captured flags; return dict with ok, dsize, div,
    anchors (ordered call reloc symbols + rip string refs). Stateless: unique scratch under ROOT."""
    scratch = tempfile.mkdtemp(prefix="cvf_", dir=os.path.join(V.ROOT, "out", "variants"))
    try:
        fname = os.path.basename(meta["src"])
        local = os.path.join(scratch, fname)
        shutil.copyfile(cand_path, local)
        obj = os.path.join(scratch, "v.obj")
        cc = V.compile_cmd(meta, V.cpath(local), V.cpath(obj))
        script = (f"{cc} > {V.cpath(scratch)}/cc.log 2>&1 && "
                  f"llvm-objdump -dr --no-show-raw-insn --disassemble-symbols={FN} {V.cpath(obj)} "
                  f"> {V.cpath(scratch)}/v.s 2>/dev/null; echo done")
        V.docker(script, SNAP)
        vs_path = os.path.join(scratch, "v.s")
        if not os.path.exists(obj) or not os.path.exists(vs_path) or os.path.getsize(vs_path) == 0:
            return {"ok": False}
        body_bytes, mask, _ = V.elf_function(obj, FN)
        tgt_bytes = V.strip_pad(V.pe_bytes(os.path.join(cdir, "tgt", f"{MOD}.efi"), TS, TE - TS))
        dsize = len(body_bytes) - len(tgt_bytes)
        vs = open(vs_path).read()
        tgt_s = open(os.path.join(cdir, "tgt", f"{MOD}.s")).read() if os.path.exists(
            os.path.join(cdir, "tgt", f"{MOD}.s")) else None
        # divergent count vs the image, normalised (register/offset-masked listing, difflib)
        import difflib
        v_n = V.norm_listing(vs)
        # target listing: disassemble the image window once and cache next to the ctx
        tcache = os.path.join(cdir, "tgt", f"{FN}.win.s")
        if not os.path.exists(tcache):
            os.makedirs(os.path.dirname(tcache), exist_ok=True)
            t_efi = V.cpath(os.path.join(cdir, "tgt", f"{MOD}.efi"))
            ts_out = V.docker(f"llvm-objdump -d --no-show-raw-insn --start-address={TS:#x} "
                              f"--stop-address={TE:#x} {t_efi}\n", SNAP).stdout
            open(tcache, "w").write(ts_out)
        t_n = V.norm_listing(open(tcache).read())
        sm = difflib.SequenceMatcher(None, t_n, v_n, autojunk=False)
        div = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal")
        # anchor sequence: ordered call reloc symbols + rip-relative data/string symbols from -dr
        anchors = []
        for ln in vs.splitlines():
            mrel = re.search(r"R_X86_64_\w+\s+(\S+)", ln)
            if mrel:
                anchors.append(mrel.group(1).split("+")[0].split("-")[0])
        return {"ok": True, "dsize": dsize, "div": div, "anchors": anchors, "vs": vs,
                "bytes": V.masked_equal(body_bytes, tgt_bytes, mask) if len(body_bytes) == len(tgt_bytes) else False}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def measure_path(p):
    return compile_and_measure(p)


# -------- selftest: compute baseline numbers, print the CVF_MAX_* to export --------
if mode == "selftest":
    r = compile_and_measure(BASE)
    if not r["ok"]:
        sys.exit("cvise-fncmp --selftest: baseline does not compile?!")
    print(f"# baseline {MOD}.{FN}: own-size delta {r['dsize']:+d}, divergent {r['div']} (difflib, "
          f"fncmp-style approx), bytes-exact={r['bytes']}, {len(r['anchors'])} call/data anchors")
    print(f"# image window [0x{TS:x},0x{TE:x})  (bake these so the inner loop skips fncmp resolution)")
    print(f"export CVF_IMG_START=0x{TS:x} CVF_IMG_LEN=0x{TE - TS:x}")
    print(f"export CVF_MAX_DSIZE={abs(r['dsize'])}")
    print(f"export CVF_MAX_DIV={r['div']}")
    sys.exit(0)

# -------- resolve the candidate file --------
if mode == "verdict":
    cand = arg or FILE
else:
    # cvise runs us in its temp dir (CVF_INVOKE_CWD) containing the candidate named FILE
    cand = os.path.join(os.environ.get("CVF_INVOKE_CWD", "."), FILE)
if not os.path.exists(cand):
    sys.exit(2 if mode == "verdict" else 1)

cand_text = open(cand, newline="").read()
base_text = open(BASE, newline="").read()
MAX_DSIZE = int(os.environ.get("CVF_MAX_DSIZE", "0"))
MAX_DIV = int(os.environ.get("CVF_MAX_DIV", "999999"))

reasons = []
ok = True
r = None
if not outside_unchanged(cand_text, base_text):
    ok = False; reasons.append("text OUTSIDE the function changed (search must stay in the body)")
missing = [t for t in TOKENS if t not in body(cand_text)]
if missing:
    ok = False; reasons.append(f"behaviour tokens missing: {missing}")
if ok:                               # only compile if the cheap gates passed
    r = compile_and_measure(cand)
    if not r["ok"]:
        ok = False; reasons.append("does not compile single-TU")
    else:
        base_anchors = compile_and_measure(BASE)["anchors"]
        if r["anchors"] != base_anchors:
            ok = False; reasons.append("call/string anchor sequence changed (behaviour not preserved)")
        if abs(r["dsize"]) > MAX_DSIZE:
            ok = False; reasons.append(f"own-size |delta| {abs(r['dsize'])} > {MAX_DSIZE}")
        if r["div"] > MAX_DIV:
            ok = False; reasons.append(f"divergent {r['div']} > {MAX_DIV}")
        # optional disasm-regex gates (lane5): steer toward/away from a specific codegen shape in the
        # CANDIDATE's disassembly, beyond source tokens. NB cvise needs the START interesting, so
        # CVF_VS_REQUIRE can only require a pattern the baseline already has; use CVF_VS_FORBID to block
        # a regression shape.
        _vreq = os.environ.get("CVF_VS_REQUIRE")
        if _vreq and not re.search(_vreq, r.get("vs", "")):
            ok = False; reasons.append(f"disasm lacks required pattern /{_vreq}/")
        _vforbid = os.environ.get("CVF_VS_FORBID")
        if _vforbid and re.search(_vforbid, r.get("vs", "")):
            ok = False; reasons.append(f"disasm has forbidden pattern /{_vforbid}/")

if mode == "verdict":
    print(f"{MOD}.{FN} candidate {cand}: {'INTERESTING' if ok else 'rejected'}")
    for x in reasons:
        print(f"  - {x}")
    if r and r.get("ok"):
        print(f"  own-size {r['dsize']:+d} (ceil {MAX_DSIZE}), divergent {r['div']} (ceil {MAX_DIV}), "
              f"bytes-exact={r.get('bytes')}")
    sys.exit(0 if ok else 1)

sys.exit(0 if ok else 1)
PY
