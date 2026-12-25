#!/usr/bin/env python3
"""Source-variant harness: compile C variants of one function exactly as the edk2 build did and rank
them against the target image's function.

usage:
  python3 -I tools/variants.py capture <Module> <Function> [--snap S] [--target-range S-E]
  python3 -I tools/variants.py run     <Module> <Function> <variants-dir> [--run NAME] [--snap S]
                                       [--target-range S-E] [--show N] [--recapture]
  python3 -I tools/variants.py gen     <Module> <Function> <out-dir> [--body FILE] [--loose]
                                       [--no-probes] [--snap S]
  python3 -I tools/variants.py extract <Module> <Function> [--snap S]     print the function's source

Run from the repo root after a full build (`make build`) has left out/<snap>/<Module>.{efi,map} and
edk2/Build. Never touches edk2/.

capture  Finds the function's input section in out/<snap>/<Module>.map, which names the object
         (.../X64/<pkg path>/<Lib>/OUTPUT/<Obj>.obj) that went into the link. Asks make itself
         (`make -n -B` on that object's rule in the generated GNUmakefile, inside goog-edk2:build) for the
         exact clang command line. Snapshots into out/variants/ctx/<Module>.<Function>/: the command
         (cmd.json), the object's DEBUG_DIR headers (AutoGen.h, StrDefs), the source file, the built
         object, the built .efi + .map, and the target .efi (tools/extract-modules.py), plus the
         target function range (from --target-range or estimated as tools/fnbyname.py does; that
         needs `make fnmatch MOD=<Module>`, run automatically if its outputs are missing). Later runs
         use only the snapshot, so a concurrent `make build` cannot pull the ground out from under a
         sweep. `run` captures automatically when no snapshot exists; --recapture refreshes it.

run      Every *.c in <variants-dir> is one variant:
           - a full .c file (it has a line starting with #include) replaces the whole source file;
           - anything else is the full replacement text of the function definition (return type
             through closing brace; extra file-scope declarations may precede it in the same file).
         Each variant (plus "_orig", the snapshot source unmodified) is written to
         out/variants/<run>/<variant>/<file>.c and compiled in one container with the captured clang
         command, changed only in: the source path, the -o path, -I<DEBUG_DIR> -> the snapshot,
         -iquote <original source dir> (so quoted relative includes still resolve) and
         -fmacro-prefix-map/-fdebug-prefix-map back to the original directory (so __FILE__ strings are
         the same). The CLANGDWARF build has no -flto (checked at capture: the command is scanned for
         it), and GenFw/lld only apply relocations, so the function's object bytes are its final
         bytes with relocation fields masked.

         GATE: _orig's function bytes must equal the built .efi's function bytes everywhere outside
         relocation fields (and equal the captured build object's section exactly). If the gate
         fails the harness says so loudly and the ranking is not trustworthy.

         Each variant is then compared with the target function:
           bytes-exact  same length and every byte outside the variant's relocation fields equal
                        (the strongest check; equivalent to "will link to the target's bytes" if the
                        relocated symbols land at the same addresses)
           insn-exact   normalized instruction listings equal (branch/call targets and rip
                        displacements masked, as tools/fndiff.sh)
           imm-exact    equal also with immediates/displacements masked (so __LINE__ values or frame
                        offsets are the only difference)
           sim          difflib ratio of the normalized listings (0..1)
         and ranked by (bytes-exact, insn-exact, sim). Per-variant unified diffs (target vs variant)
         and the full report are written to out/variants/<run>/.

gen      Writes single-rewrite variants of the function (from the snapshot source, or --body FILE) into
         <out-dir>, one file per (if-statement site, rewrite), plus gen.txt describing each. Rewrites
         are semantics-preserving:
           swap       if (C) {A} else {B}        -> if (!C) {B} else {A}   (EFI_ERROR polarity etc.)
           unelse     if (C) {..return x;} else {B} -> if (C) {..return x;} B   (early return)
           elseify    if (C) {..return x;} REST  -> if (C) {..return x;} else { REST }
           invert     if (C) {A} REST(ends in return) -> if (!C) { REST } A..  (only when A ends in return)
         Probe rewrites (default on, --no-probes to skip) are not Google source candidates but tell you
         whether a block's placement is driven by branch probability at all:
           expect0 / expect1   if (__builtin_expect (!!(C), 0|1))
         --loose adds rewrites that are NOT strictly equivalent (EFI warnings are positive codes):
           eqsucc     !EFI_ERROR (S) -> S == EFI_SUCCESS ; EFI_ERROR (S) -> S != EFI_SUCCESS
         Spelling-only rewrites (P == NULL vs !P, EFI_ERROR (S) == FALSE) give identical IR and are
         not generated.

Line numbers: a variant with a different line count shifts __LINE__ for code after it; inside the
function itself DEBUG/ASSERT line immediates then differ (imm-exact still matches).
"""
import argparse
import difflib
import glob
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _resolve_root(start=None):
    """Workspace root (the dir containing edk2/, tools/variants.py and Makefile) resolved from the
    CURRENT working directory, NOT this script's location -- so running another lane's copy of a tool
    does not silently compile THAT lane's tree (the lane6-ran-lane5 bug). Precedence: $VARIANTS_ROOT,
    then the first workspace found walking up from the cwd, then (last resort) the script's parent."""
    env = os.environ.get("VARIANTS_ROOT")
    if env:
        return os.path.abspath(env)
    d = os.path.abspath(start or os.getcwd())
    while True:
        if (os.path.isdir(os.path.join(d, "edk2")) and
                os.path.exists(os.path.join(d, "tools", "variants.py")) and
                os.path.exists(os.path.join(d, "Makefile"))):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            return os.path.dirname(HERE)
        d = nd


ROOT = _resolve_root()


def edk2_head(root=None):
    """Short edk2 HEAD SHA of the workspace's edk2 tree (printed in every report for provenance)."""
    try:
        r = subprocess.run(["git", "-C", os.path.join(root or ROOT, "edk2"), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True)
        return r.stdout.strip() or "?"
    except Exception:
        return "?"


def set_root(path):
    """Override ROOT (for --root). Callers reference the module global, so this takes effect for all
    subsequent work."""
    global ROOT
    os.environ["VARIANTS_ROOT"] = os.path.abspath(path)
    ROOT = _resolve_root()


def tree_banner(where=sys.stderr):
    print(f"[tree] ROOT={ROOT}  edk2 HEAD={edk2_head()}", file=where)


SNAP = "clang-llvmorg-24-init-211-g4584a648-1"
IMAGE = "goog-edk2:build"
TARGET_FD = "images/gce-ovmf-tdx-624ac419.fd"
WS = ("/build/work/eeea154c3ea9f6621a3a6be172c940339747/google3/blaze-out/k8-fastbuild/genfiles/third_party/"
      "edk2/ovmf_x64_csm_debug_workspace_dir/ovmf_x64_csm_debug_edk2_files_dir")


# ----------------------------------------------------------------------------------------- docker
def docker(script, snap):
    """Run a bash script in the build image with edk2 (read-only) at WS, the repo at /repro and the
    pinned clang at /opt/clang. Returns CompletedProcess (text)."""
    cmd = ["docker", "run", "--rm", "-i", "-u", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{ROOT}/edk2:{WS}:ro", "-v", f"{ROOT}:/repro", "-w", "/repro",
           "--mount", f"type=bind,src={ROOT}/toolchains/{snap},dst=/opt/clang,readonly",
           "-e", f"WORKSPACE={WS}", "-e", "HOME=/tmp",
           IMAGE, "bash", "-s"]
    return subprocess.run(cmd, input=script, capture_output=True, text=True)


def cpath(host):
    """host path under ROOT -> container path."""
    return "/repro/" + os.path.relpath(os.path.abspath(host), ROOT)


# ---------------------------------------------------------------------------------- binary formats
def elf_function(path, func):
    """(bytes, masked-offset set, section name) of FUNC in an ELF64 relocatable object."""
    d = open(path, "rb").read()
    shoff, = struct.unpack_from("<Q", d, 0x28)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3A)
    secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
    strtab = secs[shstrndx]

    def name(off, tab):
        s = tab[4] + off
        return d[s:d.index(b"\0", s)].decode()
    names = [name(s[0], strtab) for s in secs]
    idx = names.index(f".text.{func}") if f".text.{func}" in names else None
    start = 0
    size = None
    # The symbol gives the exact offset/size (and finds functions not in their own section).
    for s in secs:
        if s[1] != 2:  # SHT_SYMTAB
            continue
        st = secs[s[6]]
        for k in range(s[5] // 24):
            st_name, st_info, _o, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", d, s[4] + k * 24)
            if st_info & 0xF == 2 and name(st_name, st) == func:
                idx, start, size = st_shndx, st_value, st_size
    if idx is None:
        raise SystemExit(f"{path}: no function {func}")
    sec = secs[idx]
    if size is None:
        size = sec[5]
    body = d[sec[4] + start:sec[4] + start + size]
    mask = set()
    widths = {1: 8, 2: 4, 3: 4, 4: 4, 9: 4, 10: 4, 11: 4, 24: 8, 41: 4, 42: 4}
    for s in secs:
        if s[1] == 4 and s[7] == idx:  # SHT_RELA for this section
            for k in range(s[5] // 24):
                r_off, r_info, _a = struct.unpack_from("<QQq", d, s[4] + k * 24)
                t = r_info & 0xFFFFFFFF
                w = widths.get(t, 4)
                lo = r_off - (3 if t in (41, 42) else 0)  # GOTPCRELX may be relaxed (opcode rewritten)
                for o in range(lo, r_off + w):
                    if start <= o < start + size:
                        mask.add(o - start)
    return body, mask, names[idx]


def pe_bytes(path, addr, size):
    pe = open(path, "rb").read()
    e = struct.unpack_from("<I", pe, 0x3C)[0]
    nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
    base = struct.unpack_from("<Q", pe, e + 24 + 24)[0]
    for i in range(nsec):
        vs, va, rs, ro = struct.unpack_from("<8xIIII", pe, e + 24 + optsz + 40 * i)
        if va <= addr - base < va + min(vs, rs):
            o = ro + addr - base - va
            return pe[o:o + size]
    raise SystemExit(f"{path}: address {addr:#x} not in any section")


def masked_equal(a, b, mask):
    return len(a) == len(b) and all(x == y or i in mask for i, (x, y) in enumerate(zip(a, b)))


def strip_pad(b):
    while b and b[-1] in (0xCC, 0x90):
        b = b[:-1]
    return b


# --------------------------------------------------------------------------------- listings
LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")


def norm_listing(text, imm=False):
    out = []
    for raw in text.splitlines():
        m = LINE.match(raw)
        if not m:
            continue
        ins = re.sub(r"\s+#.*$", "", m[2])
        ins = re.sub(r"<[^>]*>", "", ins)
        ins = re.sub(r"^(j\w+|callq|call|jmp|jmpq|loop\w*)\s+0x[0-9a-f]+", r"\1 @", ins)
        ins = re.sub(r"(-?0x[0-9a-f]+)?\(%rip\)", "@(%rip)", ins)  # objects print bare (%rip)
        ins = re.sub(r"\s+", " ", ins).strip()
        if ins in ("int3", "nop") or ins.startswith("nop"):
            continue
        if imm:
            ins = re.sub(r"\$-?0x[0-9a-f]+|\$-?\d+", "$#", ins)
            ins = re.sub(r"-?0x[0-9a-f]+\(", "#(", ins)
        out.append(ins)
    return out


def frame(lst):
    for x in lst[:16]:
        m = re.match(r"sub[q]? \$(0x[0-9a-f]+), ?%rsp", x)
        if m:
            return m[1]
    return "-"


# ---------------------------------------------------------------------------- source handling
def _skip(text, i):
    """Index past a comment/string/char literal starting at i, or i if none."""
    if text.startswith("//", i):
        j = text.find("\n", i)
        return len(text) if j < 0 else j
    if text.startswith("/*", i):
        return text.index("*/", i + 2) + 2
    if text[i] in "\"'":
        q, j = text[i], i + 1
        while text[j] != q:
            j += 2 if text[j] == "\\" else 1
        return j + 1
    return i


def match(text, i):
    """i at an opening ( [ {; returns index of the matching closer."""
    pairs = {"(": ")", "{": "}", "[": "]"}
    stack = [pairs[text[i]]]
    j = i + 1
    while stack:
        k = _skip(text, j)
        if k != j:
            j = k
            continue
        c = text[j]
        if c in pairs:
            stack.append(pairs[c])
        elif c in ")}]":
            if c != stack.pop():
                raise ValueError(f"unbalanced at {j}")
        j += 1
    return j - 1


def skip_ws(text, i):
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        k = _skip(text, i) if text[i] in "/" else i
        if k == i:
            return i
        i = k
    return i


def function_span(src, func):
    """[start, end) of FUNC's definition (return-type lines through closing brace)."""
    for m in re.finditer(rf"(?m)^{re.escape(func)}\s*\(", src):
        p = match(src, m.end() - 1)
        b = skip_ws(src, p + 1)
        if b >= len(src) or src[b] != "{":
            continue
        end = match(src, b) + 1
        # walk back over the return type / modifier lines (EFI_STATUS\nEFIAPI\n)
        start = m.start()
        while start > 0:
            prev_end = start - 1
            prev_start = src.rfind("\n", 0, prev_end) + 1
            line = src[prev_start:prev_end].strip()
            if not line or line.endswith((";", "}", "*/", "{")) or line.startswith(("/", "*", "#")):
                break
            start = prev_start
        return start, end
    raise SystemExit(f"no definition of {func} found")


# ------------------------------------------------------------------------------------- capture
def ctx_dir(mod, func):
    return os.path.join(ROOT, "out", "variants", "ctx", f"{mod}.{func}")


def map_entry(mapfile, func):
    """(vma, size, container object path) of FUNC's input section."""
    lines = open(mapfile).read().splitlines()
    for i, line in enumerate(lines):
        p = line.split()
        if len(p) == 5 and p[4] == func and re.match(r"^[0-9a-f]+$", p[0]):
            for j in range(i - 1, max(0, i - 50), -1):
                m = re.search(r"\s(/\S+?/OUTPUT/)(?:[^/(]+\.lib)?\(?([^/()]+\.obj)\)?:\(", lines[j])
                if m:
                    return int(p[0], 16), int(p[2], 16), m[1] + m[2]
                m = re.search(r"\s(/\S+?/OUTPUT/\S+?\.obj):\(", lines[j])
                if m:
                    return int(p[0], 16), int(p[2], 16), m[1]
    raise SystemExit(f"{func} not found in {mapfile}")


def estimate_target_range(mod, func, snap):
    """tools/fnbyname.py's estimate. Returns (start, end) or None."""
    out = f"out/{snap}"
    need = [f"{out}/diff/{mod}.tgt.s", f"{out}/diff/{mod}.built.s", f"{out}/diff/{mod}.fn"]
    if not all(os.path.exists(os.path.join(ROOT, n)) for n in need):
        print(f"[capture] running make fnmatch MOD={mod} for the target range estimate", file=sys.stderr)
        subprocess.run(["make", "-s", "fnmatch", f"MOD={mod}", f"SNAP={snap}"], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL)
    res = subprocess.run([sys.executable, "-I", os.path.join(HERE, "fnbyname.py"), mod, func, "--snap", snap],
                         cwd=ROOT, capture_output=True, text=True)
    m = re.search(r"target 0x([0-9a-f]+)-0x([0-9a-f]+)", res.stdout)
    return (int(m[1], 16), int(m[2], 16)) if m else None


def capture(mod, func, snap, target_range=None):
    cdir = ctx_dir(mod, func)
    out = os.path.join(ROOT, "out", snap)
    mapfile, efi = os.path.join(out, f"{mod}.map"), os.path.join(out, f"{mod}.efi")
    vma, size, obj = map_entry(mapfile, func)
    if not obj.startswith(WS + "/"):
        raise SystemExit(f"object {obj} is not under the workspace")
    # map_entry yields <OUTPUT>/<basename> from the flat archive member name, but a source in a
    # subdirectory (e.g. X64/Foo.c) is compiled to <OUTPUT>/X64/Foo.obj and the GNUmakefile rule
    # uses that real path. Resolve it (and the module build dir = parent of OUTPUT) by locating the
    # object on the built tree, so `make -B <obj>` names an actual target.
    if "/OUTPUT/" not in obj:
        raise SystemExit(f"object path has no /OUTPUT/ component: {obj}")
    out_ws = obj[:obj.rindex("/OUTPUT/")] + "/OUTPUT"
    ws_to_host = lambda p: os.path.join(ROOT, "edk2", os.path.relpath(p, WS))  # noqa: E731
    matches = sorted(glob.glob(os.path.join(ws_to_host(out_ws), "**", os.path.basename(obj)),
                               recursive=True))
    if len(matches) != 1:
        raise SystemExit(f"could not resolve object {os.path.basename(obj)} under {out_ws}: "
                         f"{len(matches)} match(es)")
    obj = os.path.join(WS, os.path.relpath(matches[0], os.path.join(ROOT, "edk2")))
    mbuild = os.path.dirname(out_ws)
    script = f"cd {shlex.quote(mbuild)} && make -n -B -f GNUmakefile {shlex.quote(obj)}\n"
    r = docker(script, snap)
    cc = [ln for ln in r.stdout.splitlines() if "-c" in ln.split() and "-o" in ln.split()]
    if r.returncode or len(cc) != 1:
        raise SystemExit(f"could not recover the compile command for {obj}:\n{r.stdout}{r.stderr}")
    argv = shlex.split(cc[0])
    srcs = [a for a in argv if a.endswith((".c", ".C")) and a.startswith(WS)]
    if len(srcs) != 1:
        raise SystemExit(f"no unique source in: {cc[0]}")
    src = srcs[0]
    lto = [a for a in argv if a.startswith("-flto")]
    if lto:
        raise SystemExit(f"command uses {lto}: object bytes are not final; LTO replay not implemented")
    # Staleness guard: the #1 cause of a spurious GATE FAILED is a STALE object -- a source edited +
    # built then reverted (git checkout) without a rebuild, or an INF change AutoGen did not
    # invalidate. The GATE then compares clean source against the stale object. The object must be
    # NEWER than its inputs (source, AutoGen.h) and the snapshot .efi must be NEWER than the object
    # (a partial obj rebuild without a relink leaves the GATE comparing a fresh obj to stale .efi
    # bytes). NB: a healthy `make build` links+copies the .efi AFTER the obj, so obj<efi is the
    # normal case -- it is efi<obj that signals a skipped relink, not the reverse.
    oh = matches[0]
    om = os.path.getmtime(oh)
    stale = []
    sh = ws_to_host(src)
    autogen = ws_to_host(os.path.join(mbuild, "DEBUG", "AutoGen.h"))
    if os.path.exists(sh) and om < os.path.getmtime(sh):
        stale.append(f"older than its source ({os.path.basename(src)})")
    if os.path.exists(autogen) and om < os.path.getmtime(autogen):
        stale.append("older than its AutoGen.h (an INF/build-config change was not rebuilt)")
    if os.path.exists(efi) and os.path.getmtime(efi) < om:
        stale.append(f"newer than the snapshot {mod}.efi (the image was not relinked after this obj)")
    if stale:
        raise SystemExit(
            f"[capture] REFUSING: {os.path.basename(obj)} is {'; '.join(stale)} -- the object is STALE, "
            f"so the GATE would fail spuriously and every d-ins would be meaningless. "
            f"Rebuild first (`make build`), and after ANY library/INF change also wipe edk2/Build/OvmfX64 "
            f"first (AutoGen does not invalidate on INF edits), then re-run.")
    os.makedirs(cdir, exist_ok=True)
    for f in glob.glob(os.path.join(cdir, "debug", "*")):
        os.remove(f)
    os.makedirs(os.path.join(cdir, "debug"), exist_ok=True)
    host = lambda p: os.path.join(ROOT, "edk2", os.path.relpath(p, WS))  # noqa: E731
    dbg = os.path.join(mbuild, "DEBUG")
    for h in glob.glob(os.path.join(host(dbg), "*.h")):
        shutil.copy2(h, os.path.join(cdir, "debug"))
    shutil.copy2(host(src), os.path.join(cdir, "source.c"))
    shutil.copy2(host(obj), os.path.join(cdir, "built.obj"))
    shutil.copy2(efi, os.path.join(cdir, "built.efi"))
    shutil.copy2(mapfile, os.path.join(cdir, "built.map"))
    tdir = os.path.join(cdir, "tgt")
    os.makedirs(tdir, exist_ok=True)
    subprocess.run([sys.executable, "-I", os.path.join(HERE, "extract-modules.py"), os.path.join(ROOT, TARGET_FD),
                    tdir, mod], check=True, stdout=subprocess.DEVNULL)
    if not target_range:
        target_range = estimate_target_range(mod, func, snap)
    meta = {"module": mod, "function": func, "snap": snap, "argv": argv, "src": src, "obj": obj,
            "debug_dir": dbg, "built_vma": vma, "built_size": size,
            "target_range": list(target_range) if target_range else None,
            "root": ROOT, "edk2_head": edk2_head()}   # provenance: the tree this snapshot was built from
    json.dump(meta, open(os.path.join(cdir, "cmd.json"), "w"), indent=1)
    live = open(host(src)).read()
    print(f"[capture] {mod}.{func}: {os.path.relpath(host(src), ROOT)} -> {os.path.basename(obj)}; "
          f"built {vma:#x}+{size:#x}; target "
          f"{'%#x-%#x' % tuple(target_range) if target_range else 'UNKNOWN (use --target-range)'}",
          file=sys.stderr)
    return meta, live


def load_ctx(mod, func, snap, target_range, recapture):
    cdir = ctx_dir(mod, func)
    path = os.path.join(cdir, "cmd.json")
    if recapture or not os.path.exists(path):
        capture(mod, func, snap, target_range)
    meta = json.load(open(path))
    rec = meta.get("root")
    if rec and os.path.realpath(rec) != os.path.realpath(ROOT):
        raise SystemExit(
            f"[load_ctx] REFUSING: ctx {cdir} was captured in a DIFFERENT tree\n"
            f"  captured root: {rec}\n  current  root: {ROOT}\n"
            f"You are likely running one workspace's tool against another's snapshot (the quiet "
            f"wrong-tree measurement). Run from the intended workspace (or pass --root), or --recapture "
            f"here to rebuild the snapshot from this tree.")
    if target_range:
        meta["target_range"] = list(target_range)
        json.dump(meta, open(path, "w"), indent=1)
    live = os.path.join(ROOT, "edk2", os.path.relpath(meta["src"], WS))
    if open(live).read() != open(os.path.join(cdir, "source.c")).read():
        print(f"[warn] edk2 source changed since capture; variants are based on the snapshot "
              f"({os.path.relpath(cdir, ROOT)}/source.c). --recapture after rebuilding to refresh.",
              file=sys.stderr)
    return meta


# ------------------------------------------------------------------------------------------ run
def build_variant_source(base, func, text):
    """base is read with newline='' (edk2 sources are mostly CRLF); the variant takes its line ending."""
    eol = "\r\n" if "\r\n" in base else "\n"
    text = text.replace("\r\n", "\n")
    if re.search(r"(?m)^\s*#\s*include\b", text):
        return text.replace("\n", eol)
    s, e = function_span(base, func)
    return base[:s] + text.strip("\n").replace("\n", eol) + base[e:]


def compile_cmd(meta, src_c, obj):
    argv = list(meta["argv"])
    srcdir = os.path.dirname(meta["src"])
    sdir = os.path.dirname(src_c)
    new = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "-o":
            new += ["-o", obj]
            i += 2
            continue
        if a == meta["src"]:
            new.append(src_c)
        elif a == "-I" + meta["debug_dir"]:
            new.append("-I" + cpath(os.path.join(ctx_dir(meta["module"], meta["function"]), "debug")))
        elif a.startswith(("-MMD", "-MD")):
            pass
        else:
            new.append(a)
        i += 1
    new[1:1] = ["-iquote", srcdir, f"-fmacro-prefix-map={sdir}={srcdir}", f"-fdebug-prefix-map={sdir}={srcdir}"]
    extra = meta.get("extra_cflags") or ""
    if extra:
        # append after the response file so these override earlier flags (last-wins on the clang CLI)
        new += shlex.split(extra)
    return " ".join(shlex.quote(x) for x in new)


def run(args):
    meta = load_ctx(args.module, args.function, args.snap, args.target_range, args.recapture)
    meta["extra_cflags"] = getattr(args, "cflags", "") or ""
    func, cdir = args.function, ctx_dir(args.module, args.function)
    if not meta.get("target_range"):
        raise SystemExit("no target range: pass --target-range START-END (hex)")
    ts, te = meta["target_range"]
    base = open(os.path.join(cdir, "source.c"), newline="").read()
    vdir = os.path.abspath(args.variants)
    variants = [("_orig", base)]
    for f in sorted(glob.glob(os.path.join(vdir, "*.c"))):
        variants.append((os.path.splitext(os.path.basename(f))[0],
                         build_variant_source(base, func, open(f).read())))
    run_name = args.run or f"{args.module}.{func}.{os.path.basename(vdir.rstrip('/'))}"
    rdir = os.path.join(ROOT, "out", "variants", run_name)
    if os.path.isdir(rdir):
        shutil.rmtree(rdir)
    os.makedirs(rdir)
    fname = os.path.basename(meta["src"])
    script = ["set -u"]
    for name, text in variants:
        d = os.path.join(rdir, name)
        os.makedirs(d)
        open(os.path.join(d, fname), "w", newline="").write(text)
        c_src, c_obj = cpath(os.path.join(d, fname)), cpath(os.path.join(d, "v.obj"))
        script.append(f"{compile_cmd(meta, c_src, c_obj)} > {cpath(d)}/cc.log 2>&1 && "
                      f"llvm-objdump -d --no-show-raw-insn --disassemble-symbols={func} {c_obj} > {cpath(d)}/v.s")
    t_efi = cpath(os.path.join(cdir, "tgt", f"{args.module}.efi"))
    b_efi = cpath(os.path.join(cdir, "built.efi"))
    bv, bz = meta["built_vma"], meta["built_size"]
    script.append(f"llvm-objdump -d --no-show-raw-insn --start-address={ts:#x} --stop-address={te:#x} {t_efi} "
                  f"> {cpath(rdir)}/target.s")
    script.append(f"llvm-objdump -d --no-show-raw-insn --start-address={bv:#x} --stop-address={bv + bz:#x} {b_efi} "
                  f"> {cpath(rdir)}/built.s")
    open(os.path.join(rdir, "compile.sh"), "w").write("\n".join(script) + "\n")
    r = docker("\n".join(script) + "\n", meta["snap"])
    if r.stderr.strip():
        print(r.stderr, file=sys.stderr)

    tgt_bytes = strip_pad(pe_bytes(os.path.join(cdir, "tgt", f"{args.module}.efi"), ts, te - ts))
    tgt_s = open(os.path.join(rdir, "target.s")).read()
    t_n, t_i = norm_listing(tgt_s), norm_listing(tgt_s, imm=True)
    if not t_n:
        raise SystemExit(f"empty target listing; container stderr:\n{r.stderr}")
    built_bytes = pe_bytes(os.path.join(cdir, "built.efi"), bv, bz)
    built_n = norm_listing(open(os.path.join(rdir, "built.s")).read())

    rows, report = [], []
    gate_ok = None
    for name, _ in variants:
        d = os.path.join(rdir, name)
        vpath = os.path.join(d, "v.s")
        if not os.path.exists(vpath) or not os.path.getsize(vpath):
            log = open(os.path.join(d, "cc.log")).read().strip().splitlines()
            rows.append((name, None, "compile failed: " + (log[0] if log else "?")))
            continue
        body, mask, _sec = elf_function(os.path.join(d, "v.obj"), func)
        vs = open(os.path.join(d, "v.s")).read()
        v_n, v_i = norm_listing(vs), norm_listing(vs, imm=True)
        if name == "_orig":
            ref, _m, _s = elf_function(os.path.join(cdir, "built.obj"), func)
            g_efi = masked_equal(body, built_bytes, mask)
            g_obj = body == ref
            g_lst = v_n == built_n
            gate_ok = g_efi and g_obj
            report.append(f"GATE (_orig vs our build): efi masked-bytes {'EXACT' if g_efi else 'DIFFERENT'}, "
                          f"build object {'EXACT' if g_obj else 'DIFFERENT'}, listing "
                          f"{'equal' if g_lst else 'different'} ({len(body)} bytes, {len(mask)} reloc bytes masked)")
        sm = difflib.SequenceMatcher(None, t_n, v_n, autojunk=False)
        st = {
            "bytes": masked_equal(body, tgt_bytes, mask),
            "insn": t_n == v_n,
            "imm": t_i == v_i,
            "sim": sm.ratio(),
            "n": len(v_n),
            "size": len(body),
            "frame": frame(v_n),
            "ndiff": sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"),
        }
        diff = list(difflib.unified_diff(t_n, v_n, "target", name, n=2, lineterm=""))
        open(os.path.join(rdir, f"{name}.diff"), "w").write("\n".join(diff) + "\n")
        rows.append((name, st, ""))

    ok = [r for r in rows if r[1]]
    # size objective (lane1): a variant at the target's exact SIZE stops the downstream cascade even
    # when its bytes still differ, so rank bytes-exact first, then |size delta|==0, then d-ins.
    ok.sort(key=lambda r: (not r[1]["bytes"], abs(r[1]["size"] - len(tgt_bytes)), r[1]["ndiff"],
                           not r[1]["insn"], not r[1]["imm"], -r[1]["sim"]))
    hdr = (f"{args.module}.{func}: target {ts:#x}-{te:#x} ({len(t_n)} insns, frame {frame(t_n)}, "
           f"{len(tgt_bytes)} bytes)  run {os.path.relpath(rdir, ROOT)}")
    lines = [hdr] + report
    if gate_ok is False:
        lines.append("!!! GATE FAILED: the harness does not reproduce our build; rankings are not trustworthy !!!")
    lines.append(f"{'variant':32} {'bytes':5} {'insn':4} {'imm':4} {'sim':>6} {'insns':>5} {'frame':>6} "
                 f"{'d-ins':>5} {'nbytes':>6} {'dsize':>6}")
    for name, st, _ in ok:
        lines.append(f"{name:32} {'YES' if st['bytes'] else 'no':5} {'YES' if st['insn'] else 'no':4} "
                     f"{'YES' if st['imm'] else 'no':4} {st['sim']:6.3f} {st['n']:5} {st['frame']:>6} "
                     f"{st['ndiff']:5} {st['size']:>6} {st['size'] - len(tgt_bytes):>+6}")
    for name, _st, err in rows:
        if err:
            lines.append(f"{name:32} {err}")
    text = "\n".join(lines)
    open(os.path.join(rdir, "report.txt"), "w").write(text + "\n")
    print(text)
    if args.show:
        for name, _st, _ in ok[:args.show]:
            print(f"\n--- {name} (target vs variant, first 60 diff lines)")
            print("\n".join(open(os.path.join(rdir, f"{name}.diff")).read().splitlines()[:60]))
    return 0 if gate_ok else 1


# ------------------------------------------------------------------------------------------ gen
def if_sites(text):
    """Yield dicts for every braced `if (C) {..}` [else {..}] in text."""
    i = 0
    while i < len(text):
        k = _skip(text, i)
        if k != i:
            i = k
            continue
        if text.startswith("if", i) and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) \
                and not (text[i + 2:i + 3].isalnum() or text[i + 2:i + 3] == "_"):
            p = skip_ws(text, i + 2)
            if p < len(text) and text[p] == "(":
                pe = match(text, p)
                b = skip_ws(text, pe + 1)
                if b < len(text) and text[b] == "{":
                    be = match(text, b)
                    site = {"start": i, "cond": (p + 1, pe), "then": (b, be + 1), "else": None,
                            "elseif": text[max(0, i - 5):i].strip() == "else" or
                            text[max(0, i - 6):i].rstrip().endswith("else")}
                    e = skip_ws(text, be + 1)
                    if text.startswith("else", e) and not text[e + 4:e + 5].isalnum():
                        f = skip_ws(text, e + 4)
                        if text[f] == "{":
                            site["else"] = (f, match(text, f) + 1)
                        else:
                            site["else"] = ("chain", f)
                    site["end"] = site["else"][1] if site["else"] and site["else"][0] != "chain" else be + 1
                    yield site
        i += 1


def negate(c):
    c = c.strip()
    m = re.fullmatch(r"!\s*(EFI_ERROR|RETURN_ERROR)\s*\((.*)\)", c, re.S)
    if m and match(c, c.index("(")) == len(c) - 1:
        return f"{m[1]} ({m[2]})"
    m = re.fullmatch(r"(EFI_ERROR|RETURN_ERROR)\s*\((.*)\)", c, re.S)
    if m and match(c, c.index("(")) == len(c) - 1:
        return f"!{m[1]} ({m[2]})"
    if c.count("==") + c.count("!=") == 1 and not re.search(r"&&|\|\||\?", c):
        return c.replace("==", "!=") if "==" in c else c.replace("!=", "==")
    if c.startswith("!") and re.fullmatch(r"!\s*[\w\->.]+", c):
        return c[1:].strip()
    return f"!({c})"


def ends_in_return(block):
    inner = block[1:-1]
    stmts = re.sub(r"/\*.*?\*/|//[^\n]*", "", inner, flags=re.S).strip()
    return bool(re.search(r"(^|[;{}\s])(return\b[^;]*|goto\s+\w+|break|continue);\s*$", stmts))


def line_indent(text, pos):
    ls = text.rfind("\n", 0, pos) + 1
    return re.match(r"[ \t]*", text[ls:])[0]


def reindent(body, delta):
    out = []
    for ln in body.split("\n"):
        if not ln.strip():
            out.append("")
        elif delta > 0:
            out.append(" " * delta + ln)
        else:
            out.append(ln[min(-delta, len(ln) - len(ln.lstrip(" "))):])
    return "\n".join(out)


def block_inner(text, blk):
    """Inner text of a {...} block without the surrounding newline/indent."""
    s = text[blk[0] + 1:blk[1] - 1]
    s = s[s.index("\n") + 1:] if "\n" in s else s
    return s.rstrip()


def enclosing_close(text, pos):
    """Index of the } that closes the block containing pos."""
    depth, i = 0, pos
    while i < len(text):
        k = _skip(text, i)
        if k != i:
            i = k
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            if depth == 0:
                return i
            depth -= 1
        i += 1
    return None


def rewrites(fn, loose, probes, line0=1):
    out = []
    sites = list(if_sites(fn))
    for n, s in enumerate(sites):
        c0, c1 = s["cond"]
        cond = fn[c0:c1]
        line = fn.count("\n", 0, s["start"]) + line0
        ind = line_indent(fn, s["start"])
        tag = f"s{n:02d}L{line}"
        then = fn[s["then"][0]:s["then"][1]]
        if s["else"] and s["else"][0] != "chain":
            els = fn[s["else"][0]:s["else"][1]]
            out.append((f"{tag}-swap", f"line {line}: if ({cond.strip()}) A else B -> if ({negate(cond)}) B else A",
                        fn[:s["start"]] + f"if ({negate(cond)}) {els} else {then}" + fn[s["end"]:]))
            if ends_in_return(then):
                rest = reindent(block_inner(fn, s["else"]), -2)
                out.append((f"{tag}-unelse", f"line {line}: drop else after returning then-block",
                            fn[:s["start"]] + f"if ({cond.strip()}) {then}\n\n{rest}" + fn[s["end"]:]))
        elif not s["else"]:
            close = enclosing_close(fn, s["end"])
            rest = fn[s["end"]:close].rstrip()
            if close is not None and rest.strip():
                rest_body = rest.lstrip("\n")
                if ends_in_return(then):
                    out.append((f"{tag}-elseify", f"line {line}: wrap the code after the returning if in else",
                                fn[:s["start"]] + f"if ({cond.strip()}) {then} else {{\n" + reindent(rest_body, 2)
                                + f"\n{ind}}}\n" + line_indent(fn, close) + fn[close:]))
                    tail = rest_body.rstrip()
                    if re.search(r"return\b[^;]*;\s*$", tail):
                        out.append((f"{tag}-invert", f"line {line}: if (!C) {{rest}} then-body (early exit inverted)",
                                    fn[:s["start"]] + f"if ({negate(cond)}) {{\n" + reindent(rest_body, 2)
                                    + f"\n{ind}}}\n\n" + reindent(block_inner(fn, s["then"]), -2) + "\n"
                                    + line_indent(fn, close) + fn[close:]))
        if probes:
            for v in (0, 1):
                out.append((f"{tag}-expect{v}", f"line {line}: __builtin_expect (!!({cond.strip()}), {v}) [probe]",
                            fn[:c0] + f"__builtin_expect (!!({cond.strip()}), {v})" + fn[c1:]))
        if loose and re.search(r"EFI_ERROR\s*\(", cond):
            c2 = re.sub(r"!\s*EFI_ERROR\s*\(\s*([^()]+?)\s*\)", r"(\1 == EFI_SUCCESS)", cond)
            c2 = re.sub(r"(?<![!\w])EFI_ERROR\s*\(\s*([^()]+?)\s*\)", r"(\1 != EFI_SUCCESS)", c2)
            out.append((f"{tag}-eqsucc", f"line {line}: EFI_ERROR -> ==/!= EFI_SUCCESS [loose: warnings differ]",
                        fn[:c0] + c2 + fn[c1:]))
    return out


def gen(args):
    line0 = 1
    if args.body:
        fn = open(args.body).read()
    else:
        load_ctx(args.module, args.function, args.snap, None, False)
        src = open(os.path.join(ctx_dir(args.module, args.function), "source.c")).read()
        s, e = function_span(src, args.function)
        fn = src[s:e]
        line0 = src.count("\n", 0, s) + 1
    os.makedirs(args.out, exist_ok=True)
    idx = []
    for name, desc, text in rewrites(fn, args.loose, not args.no_probes, line0):
        open(os.path.join(args.out, f"{name}.c"), "w").write(text + "\n")
        idx.append(f"{name}.c\t{desc}")
    open(os.path.join(args.out, "gen.txt"), "w").write("\n".join(idx) + "\n")
    print("\n".join(idx))


def extract(args):
    load_ctx(args.module, args.function, args.snap, None, False)
    src = open(os.path.join(ctx_dir(args.module, args.function), "source.c")).read()
    s, e = function_span(src, args.function)
    print(src[s:e])


def rng(s):
    a, b = s.split("-")
    return int(a, 16), int(b, 16)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("capture", "run", "gen", "extract"):
        p = sub.add_parser(c)
        p.add_argument("module")
        p.add_argument("function")
        p.add_argument("--snap", default=SNAP)
        p.add_argument("--root", help="workspace root (default: found by walking up from the cwd); "
                                      "overrides $VARIANTS_ROOT and the script location")
        if c == "run":
            p.add_argument("variants")
            p.add_argument("--run")
            p.add_argument("--show", type=int, default=0)
            p.add_argument("--recapture", action="store_true")
            p.add_argument("--cflags", default="", help="extra clang flags appended to the compile (build-flag sweep)")
        if c in ("run", "capture"):
            p.add_argument("--target-range", type=rng)
        if c == "gen":
            p.add_argument("out")
            p.add_argument("--body")
            p.add_argument("--loose", action="store_true")
            p.add_argument("--no-probes", action="store_true")
    a = ap.parse_args()
    if getattr(a, "root", None):
        set_root(a.root)
    tree_banner()
    os.chdir(ROOT)
    if a.cmd == "capture":
        capture(a.module, a.function, a.snap, a.target_range)
    elif a.cmd == "run":
        sys.exit(run(a))
    elif a.cmd == "gen":
        gen(a)
    else:
        extract(a)


if __name__ == "__main__":
    main()
