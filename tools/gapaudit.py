#!/usr/bin/env python3
"""Code-gap audit: does the target module contain instructions our build has no source for?

usage: python3 -I tools/gapaudit.py [Module | Module@GUIDPREFIX ...] [--status functional|remaining|...]
                                    [--all] [--abi] [--top N] [--snap SNAP] [--fd TARGET.fd]

Run from anywhere; paths are relative to the repo root. With no module names, --status picks the
modules of that status from notes/module-status.txt and --all takes every module listed there (the
non-identical ones). A module with two FFS copies (CpuMpPei, CpuDxe) is named Module@GUIDPREFIX as in
module-status.txt; a bare name then means the first copy in the image.

For each module: extracts the target PE from the .fd (as tools/extract-modules.py does, plus the FFS
GUID), disassembles the target and built .efi with llvm-objdump (in the goog-edk2:build image when
llvm-objdump is not on PATH; listings cached in out/gapaudit/), and masks every instruction down to
mnemonic + registers (branch/call targets, rip displacements, other displacements and immediates all
masked, int3/nop padding dropped). Then:

  1. totals    instruction counts, target vs built.
  2. multiset  order-free: target-only = sum over masked instructions of max(0, count_t - count_b);
               built-only the reverse. Immune to layout and function order. The primary signal.
  3. functions every built input section (one function for C, one .nasm object for asm) of 8 or more
               instructions whose masked body occurs verbatim in the target is anchored (exact). The
               target code between anchors (gaps) is cut into functions at entry points found without
               symbols: direct call targets, lea-taken code addresses, code pointers stored in data and
               the anchors' edges. Each remaining built function is paired with the most similar target
               function, first in the gap its built neighbours predict, then anywhere, then as a run of
               2-4 adjacent built functions (the target inlined or merged them). Each pair is diffed
               (difflib opcodes): target-only / built-only instructions per function. Target functions
               left unpaired are "unattributed" and listed with the source files (ASSERT __FILE__
               strings) and first string they reference; built functions left unpaired count as
               built-only.
  4. split     "own" = the module's own .lib functions (AutoGen glue excluded) vs "closure" = library
               functions, AutoGen and unattributed target code. Missing module logic shows in own;
               a different library set or library version shows in closure.
  5. top functions by net (target-only minus built-only) and the biggest target-only runs as raw
               (unmasked) target instructions with rip-relative strings resolved.
  6. ABI       HEURISTIC calling-convention check of every paired non-exact C function (first 12
               instructions, see abi_guess): "ABI: target ms_abi / built sysv" usually means a missing
               EFIAPI. --abi prints only these lines.

Each "over-represented in our build" (net built-only) function is masked-searched across the whole
target .text (masked_run): a full match prints "PRESENT in target @ addr: mis-attributed, NOT
over-emitted" -- the function's bytes ARE in the image, just placed in the wrong gap by the anchor
pass, so it is not real over-emission. Only functions with no masked match are genuinely built-only.

The target's .text also holds its read-only data after the code; the code end is found from our data
(see target_code_end) and windows of improbable instructions (data disassembled as code) are dropped
from both sides and counted.

Reading it: register-allocation, __LINE__ and layout noise is balanced (target-only ~ built-only).
Missing code shows as target-only well above built-only, in own functions or as unattributed target
functions. Pairing is a heuristic; the multiset numbers do not depend on it.

Per-module report: out/gapaudit/<Module>.txt. One summary line per module on stdout.
"""
import argparse
import bisect
import collections
import difflib
import glob
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SNAP = "clang-llvmorg-24-init-211-g4584a648-1"
FD = "images/gce-ovmf-tdx-624ac419.fd"
BUILD = "edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64"
WORK = "out/gapaudit"
IMAGE = "goog-edk2:build"
MIN_ANCHOR = 8  # shorter bodies match in too many places once immediates are masked

_spec = importlib.util.spec_from_file_location("extract", os.path.join(HERE, "extract-modules.py"))
extract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(extract)


# ---------------------------------------------------------------- inputs

def target_modules(fd):
    """[(ui name, FFS GUID upper-case, PE bytes)] in image order."""
    b = extract.load(fd)
    out = []
    for o, s, _t in extract.files(b):
        d = b[o:o + s]
        name = pe = None
        for k, c in extract.secs(d):
            if k == 0x15:
                name = c.decode("utf-16-le").rstrip("\0")
            if k in (0x10, 0x12):
                pe = c
        if name and pe:
            out.append((name, str(uuid.UUID(bytes_le=d[:16])).upper(), pe))
    return out


def status_modules(status=None):
    out = []
    for line in open(os.path.join(ROOT, "notes/module-status.txt")):
        p = line.split()
        if p and not line.startswith("#") and len(p) >= 2 and (status is None or p[1] == status):
            out.append(p[0])
    return out


def built_paths(name, guid, snap):
    """(built .efi, built .map) for a module; GUID copies come from their own edk2 Build dir."""
    out = os.path.join(ROOT, "out", snap)
    efi = os.path.join(out, name + ".efi")
    if os.path.exists(efi):
        return efi, os.path.join(out, name + ".map")
    # several FFS copies: out/<snap>/<Name>_<guid>.efi; out/<snap>/<Name>.map is just the last copied,
    # so take the map from the matching Build/<pkg>/<Name>/<guid or Name>/DEBUG dir.
    efis = [p for p in glob.glob(os.path.join(out, name + "_*.efi"))
            if os.path.basename(p)[len(name) + 1:-4].upper() == guid]
    if not efis:
        return None, None
    maps = glob.glob(os.path.join(ROOT, BUILD, "**", name, "*", "DEBUG", name + ".map"), recursive=True)
    own = [m for m in maps if m.split(os.sep)[-3].upper() == guid]
    default = [m for m in maps if m.split(os.sep)[-3] == name]
    return efis[0], (own or default or [None])[0]


def map_units(path):
    """The built .text output section from the linker map: (code, data).

    code: [(addr, size, name, lib, is_asm)] for every code input section (.text*), in address order;
    data: [(addr, size)] for the read-only data the linker also put in .text (.rodata*, .data*)."""
    out_sec = re.compile(r"^\s+[0-9a-f]+\s+[0-9a-f]+\s+[0-9a-f]+\s+\d+ (\.\S+)$")
    in_sec = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+.*/OUTPUT/([^/(]+)\([^)]*\):\((\.[a-z]+)([^)]*)\)$")
    sym = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+[0-9a-f]+\s+1\s+([A-Za-z_.$][\w.$]*)$")
    code, data, cur, where = [], [], None, None
    for line in open(path):
        m = out_sec.match(line)
        if m:
            where = m[1]
            continue
        if where != ".text":
            continue
        m = in_sec.match(line)
        if m:
            addr, size, lib, kind = int(m[1], 16), int(m[2], 16), m[3], m[4]
            cur = None
            if size and kind == ".text":
                cur = [addr, size, None, lib, not m[5]]  # a bare (.text) section is assembler code
                code.append(cur)
            elif size:
                data.append((addr, size))
            continue
        m = sym.match(line)
        if m and cur is not None and cur[2] is None and not m[2].startswith("@"):
            cur[2] = m[2]
    for u in code:
        u[2] = u[2] or f"<anon@{u[0]:x}>"
    return sorted(tuple(u) for u in code), sorted(data)


# ---------------------------------------------------------------- disassembly

def disassemble(jobs):
    """jobs: [(efi, listing)]; runs llvm-objdump -d on .text for every stale listing."""
    todo = [(e, s) for e, s in jobs if not os.path.exists(s) or os.path.getmtime(s) < os.path.getmtime(e)]
    if not todo:
        return
    cmd = " && ".join(f"llvm-objdump -d --no-show-raw-insn -j .text '{{r}}/{os.path.relpath(e, ROOT)}' "
                      f"> '{{r}}/{os.path.relpath(s, ROOT)}'" for e, s in todo)
    if shutil.which("llvm-objdump"):
        subprocess.run(["bash", "-c", cmd.replace("{r}", ROOT)], check=True)
    else:
        subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-v", f"{ROOT}:/r",
                        IMAGE, "bash", "-c", cmd.replace("{r}", "/r")], check=True)


LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")


def mask(ins):
    ins = re.sub(r"\s+#.*$", "", ins)
    ins = re.sub(r"<[^>]*>", "", ins)
    ins = re.sub(r"^(j\w+|callq?|jmpq?|loop\w*)\s+0x[0-9a-f]+", r"\1 @", ins)
    ins = re.sub(r"-?0x[0-9a-f]+\(%rip\)", "@(%rip)", ins)
    ins = re.sub(r"\$-?(0x[0-9a-f]+|\d+)", "$i", ins)        # immediates (__LINE__, sizes, constants)
    ins = re.sub(r"-?0x[0-9a-f]+(?=\()", "d", ins)           # displacements (stack frame, fields)
    return re.sub(r"\s+", " ", ins).strip()


def masked_run(needle, haystack):
    """Longest run of `needle` (a list of masked insns) found in `haystack` (masked insns), anchored
    at a matching first insn. Returns (run_len, haystack_index). run_len == len(needle) means the whole
    sequence is present -- i.e. the function's bytes DO exist in the target, so a tool should not call
    it absent / over-emitted / unpaired; it is a name/object mis-match. Fast enough for per-function
    checks (anchored on the first insn)."""
    if not needle:
        return 0, -1
    best, at, first = 0, -1, needle[0]
    for i, h in enumerate(haystack):
        if h != first:
            continue
        l = 1
        while i + l < len(haystack) and l < len(needle) and haystack[i + l] == needle[l]:
            l += 1
        if l > best:
            best, at = l, i
            if best == len(needle):
                break
    return best, at


def in_units(b, units):
    """The built instructions that lie in a code input section (drops disassembled .rodata)."""
    starts = [u[0] for u in units]
    out = []
    for x in b:
        k = bisect.bisect_right(starts, x[0]) - 1
        if k >= 0 and x[0] < units[k][0] + units[k][1]:
            out.append(x)
    return out


IMPROBABLE = re.compile(r"<unknown>|\(bad\)|^(ins[bwl]|outs[bwl]|lcall|ljmp|lret|les|lds|iret\w*|hlt)\b"
                        r"|^addb\s+%al, \(%rax\)")


def drop_data(stream, radius=4, need=3):
    """Drops data disassembled as code: any instruction within `radius` of `need` or more improbable
    ones (invalid encodings, string I/O, far transfers, 00 00 pairs). Returns (kept, dropped count)."""
    bad = [bool(IMPROBABLE.search(x[2])) for x in stream]
    if not any(bad):
        return stream, 0
    pre = [0]
    for f in bad:
        pre.append(pre[-1] + f)
    keep = [pre[min(len(bad), k + radius + 1)] - pre[max(0, k - radius)] < need for k in range(len(bad))]
    return [x for x, k in zip(stream, keep) if k], keep.count(False)


def listing(path):
    """[(addr, masked, raw)] with int3/nop padding dropped."""
    out = []
    for raw in open(path):
        m = LINE.match(raw)
        if not m:
            continue
        ins = m[2].strip()
        if ins.startswith(("int3", "nop")) or not ins:
            continue
        out.append((int(m[1], 16), mask(ins), ins))
    return out


# ---------------------------------------------------------------- string hints for snippets

def pe_sections(pe):
    """(image base, [(va, vsize, raw off, raw size)]) for a PE32+ image (objdump address = base + va)."""
    if pe[:2] != b"MZ":
        return 0, []
    e = struct.unpack_from("<I", pe, 0x3C)[0]
    nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
    base = struct.unpack_from("<Q", pe, e + 24 + 24)[0]
    return base, [struct.unpack_from("<8xIIII", pe, e + 24 + optsz + 40 * i) for i in range(nsec)]


def file_off(pe, addr):
    base, secs = pe_sections(pe)
    for vs, va, rs, ro in secs:
        if va <= addr - base < va + min(vs, rs):
            return ro + addr - base - va
    return None


def pe_reader(pe):
    """addr -> printable (ASCII or UTF-16) string at that objdump address in the PE, or None."""
    def read(a):
        o = file_off(pe, a)
        if o is None:
            return None
        m = re.match(rb"([\x20-\x7e\t\r\n]{3,400})\x00", pe[o:o + 401])
        if m:
            return m[1].decode()[:100]
        m = re.match(rb"((?:[\x20-\x7e\t\r\n]\x00){3,400})\x00\x00", pe[o:o + 802])
        if m:
            return "L" + m[1].decode("utf-16-le")[:100]
        return None
    return read


def code_pointers(pe):
    """Every aligned 8-byte value in the PE's non-code sections, as candidate code addresses (the
    caller keeps those inside the code range): function pointers in protocol/PPI tables."""
    base, secs = pe_sections(pe)
    out = set()
    for vs, va, rs, ro in secs[1:]:
        blob = pe[ro:ro + min(vs, rs)]
        out.update(struct.unpack_from("<Q", blob, o)[0] for o in range(0, len(blob) - 7, 8))
    return out


def target_code_end(tpe, bpe, bcode_end):
    """Objdump address where the target's code ends and its read-only data starts.

    The linker puts the read-only data after the code in .text. Every distinctive 16-byte chunk of our
    built data (from the end of the last code section on) that occurs exactly once in the target marks
    target data; the lowest such hit is an upper bound for the end of the target's code."""
    tbase, tsecs = pe_sections(tpe)
    vs, va, rs, ro = tsecs[0]
    text = tpe[ro:ro + min(vs, rs)]
    bbase, bsecs = pe_sections(bpe)
    bvs, bva, brs, bro = bsecs[0]
    start = file_off(bpe, bcode_end)
    hits = []
    for o in range(start, bro + min(bvs, brs) - 16, 16):
        chunk = bpe[o:o + 16]
        if len(set(chunk)) < 8:
            continue
        hit = text.find(chunk)
        if hit >= 0 and text.find(chunk, hit + 1) < 0:
            hits.append(hit)
    # NUL-terminated strings of our data too (they need not sit on a 16-byte boundary)
    for m in re.finditer(rb"[\x20-\x7e\t\r\n]{8,}\x00", bpe[start:bro + min(bvs, brs)]):
        hit = text.find(m[0])
        if hit >= 0 and text.find(m[0], hit + 1) < 0:
            hits.append(hit)
    if hits:
        return tbase + va + min(hits)
    return None


def annotate(raw, strings):
    m = re.search(r"#\s*0x([0-9a-f]+)", raw)
    s = strings(int(m[1], 16)) if m else None
    raw = re.sub(r"\s+", " ", raw)
    return f"{raw}    ; {s!r}" if s else raw


# ---------------------------------------------------------------- analysis

def multiset(t, b):
    ct, cb = collections.Counter(x for _, x, _ in t), collections.Counter(x for _, x, _ in b)
    return sum((ct - cb).values()), sum((cb - ct).values()), (ct - cb), (cb - ct)


def analyse(t, b, units, data_ptrs=()):
    """Anchor, cut gaps into target functions, pair and diff. Returns (spans, stats, unattributed
    target functions [(start idx, end idx)], number anchored)."""
    tm = [x for _, x, _ in t]
    baddr = [a for a, _, _ in b]
    # built instruction index ranges per unit
    spans = []
    for addr, size, name, lib, asm in units:
        i, j = bisect.bisect_left(baddr, addr), bisect.bisect_left(baddr, addr + size)
        spans.append((i, j, name, lib, addr, asm))
    index = collections.defaultdict(list)
    for k in range(len(tm) - MIN_ANCHOR + 1):
        index[tuple(tm[k:k + MIN_ANCHOR])].append(k)
    claimed = [False] * len(tm)
    anchor = {}  # unit idx -> target start index
    order = sorted(range(len(spans)), key=lambda u: spans[u][0] - spans[u][1])  # largest first
    for u in order:
        i, j = spans[u][:2]
        if j - i < MIN_ANCHOR:
            continue
        seq = [b[x][1] for x in range(i, j)]
        for k in index.get(tuple(seq[:MIN_ANCHOR]), ()):
            if tm[k:k + len(seq)] == seq and not any(claimed[k:k + len(seq)]):
                anchor[u] = k
                for x in range(k, k + len(seq)):
                    claimed[x] = True
                break
    # target gaps: maximal unclaimed runs, keyed by start index
    gaps, k = {}, 0
    while k < len(tm):
        if claimed[k]:
            k += 1
            continue
        s = k
        while k < len(tm) and not claimed[k]:
            k += 1
        gaps[s] = k
    gap_ending = {e: s for s, e in gaps.items()}  # gap end index -> gap start
    nxt, upcoming = {}, None  # unit idx -> target start index of the next anchored unit (built order)
    for u in reversed(range(len(spans))):
        if u in anchor:
            upcoming = anchor[u]
        nxt[u] = upcoming
    assigned = collections.defaultdict(list)  # gap start -> [unit idx]
    unplaced = []
    last = None  # target end index of the previous anchored unit (built order)
    for u in range(len(spans)):
        i, j = spans[u][:2]
        if u in anchor:
            last = anchor[u] + (j - i)
            continue
        if j == i:
            continue
        g = 0 if last is None else last
        if g in gaps:                                      # the gap right after the previous anchor
            assigned[g].append(u)
        elif nxt[u] is not None and nxt[u] in gap_ending:  # or right before the next one
            assigned[gap_ending[nxt[u]]].append(u)
        elif nxt[u] is None and len(tm) in gap_ending:     # or the trailing gap
            assigned[gap_ending[len(tm)]].append(u)
        else:
            unplaced.append(u)
    for g in assigned:
        assigned[g].sort()
    # Split every gap into target functions. Entry points are known without symbols: direct call
    # targets, code addresses taken with lea (callbacks), code pointers stored in data (protocol and
    # PPI tables) and the anchors' edges.
    lo, hi = t[0][0], t[-1][0]
    starts = {p for p in data_ptrs if lo <= p <= hi}
    for _, _, raw in t:
        m = re.match(r"callq?\s+0x([0-9a-f]+)", raw) or (
            raw.startswith("lea") and "(%rip)" in raw and re.search(r"#\s*0x([0-9a-f]+)", raw))
        if m and lo <= int(m[1], 16) <= hi:
            starts.add(int(m[1], 16))
    pieces = {}  # gap start -> [(start idx, end idx)]
    for g, e in gaps.items():
        cut = [k for k in range(g + 1, e) if t[k][0] in starts]
        pieces[g] = list(zip([g] + cut, cut + [e]))
    stats = {u: {"t": 0, "b": 0, "trange": None, "runs": []} for u in range(len(spans))}
    bseq = {u: [b[x][1] for x in range(spans[u][0], spans[u][1])] for u in range(len(spans))}

    def match(us, ps, floor, close=None):
        """Greedy one-to-one pairing of built functions with target pieces by similarity (masked
        ratio >= floor; with `close`, lengths must also agree within that fraction)."""
        cand = []
        for u in us:
            for p in ps:
                n, m = len(bseq[u]), p[1] - p[0]
                if min(n, m) * 3 + 8 < max(n, m) or (close and abs(n - m) > close * max(n, m)):
                    continue
                sm = difflib.SequenceMatcher(None, tm[p[0]:p[1]], bseq[u], autojunk=False)
                if sm.real_quick_ratio() < floor or sm.quick_ratio() < floor:
                    continue
                r = sm.ratio()
                if r >= floor:
                    cand.append((r, u, p, sm))
        done_u, done_p = set(), set()
        for r, u, p, sm in sorted(cand, key=lambda c: -c[0]):
            if u in done_u or p in done_p:
                continue
            done_u.add(u)
            done_p.add(p)
            s = stats[u]
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == "equal":
                    continue
                s["b"] += j2 - j1
                s["t"] += i2 - i1
                if i2 > i1:
                    s["runs"].append((i2 - i1 - (j2 - j1), p[0] + i1, p[0] + i2))
            s["trange"] = (t[p[0]][0], t[p[1] - 1][0])
            s["tstart"] = p[0]
        return done_u, done_p

    left_u, left_p = list(unplaced), []
    for g in gaps:  # first within the gap the anchors predict
        us = assigned.get(g, [])
        mu, mp = match(us, pieces[g], 0.4)
        left_u += [u for u in us if u not in mu]
        left_p += [p for p in pieces[g] if p not in mp]
    mu, mp = match(left_u, left_p, 0.6)  # then anywhere: functions placed elsewhere in the target
    left_u = [u for u in left_u if u not in mu]
    left_p = [p for p in left_p if p not in mp]
    # then runs of 2-4 built functions adjacent in our build against one target piece (the target
    # inlined or tail-merged them, so no call target separates them there). A run is scored as a
    # temporary extra unit; its diff is credited to the run's first function.
    for n in (2, 3, 4):
        lu = sorted(left_u)
        runs = [tuple(lu[k:k + n]) for k in range(len(lu) - n + 1) if lu[k + n - 1] - lu[k] == n - 1]
        if not runs:
            continue
        virt = {}
        for run in runs:
            v = len(spans)
            spans.append((0, sum(len(bseq[u]) for u in run), "+".join(spans[u][2] for u in run),
                          spans[run[0]][3], 0, False))
            bseq[v] = sum((bseq[u] for u in run), [])
            stats[v] = {"t": 0, "b": 0, "trange": None, "runs": []}
            virt[v] = run
        mu, mp = match(list(virt), left_p, 0.45, close=0.2)
        used = set()
        for v in sorted(mu, key=lambda v: -stats[v].get("tstart", 0)):
            run = virt[v]
            if used & set(run):
                continue
            used |= set(run)
            s, first = stats[v], stats[run[0]]
            first.update(t=first["t"] + s["t"], b=first["b"] + s["b"], runs=first["runs"] + s["runs"],
                         tstart=s["tstart"])
            for u in run:
                stats[u]["trange"] = s["trange"]
                stats[u]["merged"] = spans[v][2]
                left_u.remove(u)
            left_p.remove(next(p for p in left_p if p[0] == s["tstart"]))
        for v in virt:
            del stats[v], bseq[v]
        del spans[min(virt):]
    for u in left_u:
        stats[u]["b"] = spans[u][1] - spans[u][0]
        stats[u]["trange"] = "no target match"
    unattributed = sorted(left_p)
    for u, k in anchor.items():
        stats[u]["trange"] = ("exact", t[k][0])
    return spans, stats, unattributed, len(anchor)


# ---------------------------------------------------------------- calling convention (heuristic)

REGFAM = {}
for _fam, _names in {"rdi": "rdi edi di dil", "rsi": "rsi esi si sil", "rcx": "rcx ecx cx cl",
                     "rdx": "rdx edx dx dl", "r8": "r8 r8d r8w r8b", "r9": "r9 r9d r9w r9b"}.items():
    for _n in _names.split():
        REGFAM[_n] = _fam
ABI_WINDOW = 12


def abi_guess(raws):
    """'ms_abi', 'sysv' or None from a function's first instructions (raw AT&T text). Heuristic.

    SysV: %rdi/%rsi read (other than by push) before being written: they carry arguments 1-2.
    ms_abi (EFIAPI): %rdi/%rsi pushed in the prologue (callee-saved only under ms_abi), %xmm6+ saved,
    or %rcx/%rdx/%r8/%r9 read before written with no %rdi/%rsi read. SysV wins when both appear."""
    written, sysv, ms, msarg = set(), False, False, False
    for raw in raws[:ABI_WINDOW]:
        ins = re.sub(r"\s+", " ", re.sub(r"\s+#.*$", "", raw)).strip()
        mn, _, ops = ins.partition(" ")
        if re.match(r"movaps\s+%xmm(6|7|8|9|1[0-5]),", ins):
            ms = True
        regs = re.findall(r"%([a-z0-9]+)", ops)
        parts = [p.strip() for p in re.split(r",(?![^(]*\))", ops) if p.strip()]
        dst = parts[-1] if len(parts) >= 2 else None
        is_save = mn.startswith("push")  # a store to the stack may be a SysV spill, so only push counts
        zero = mn.startswith(("xor", "sub")) and len(parts) == 2 and parts[0] == parts[1]
        pop = mn.startswith("pop")
        noread_dst = mn.startswith(("mov", "lea", "set")) or zero
        if pop or zero:
            reads = []
        elif dst and dst.startswith("%") and not mn.startswith(("cmp", "test", "bt")):
            reads = re.findall(r"%([a-z0-9]+)", ",".join(parts[:-1]))
            if not noread_dst:
                reads.append(dst[1:])  # read-modify-write
        else:
            reads = regs
        for r in reads:
            fam = REGFAM.get(r)
            if not fam or fam in written:
                continue
            if fam in ("rdi", "rsi"):
                if is_save:
                    ms = True
                else:
                    sysv = True
            else:
                msarg = True
        wr = parts[-1] if pop or zero or (dst and dst.startswith("%") and not mn.startswith(("cmp", "test", "bt"))) else None
        if wr and wr.startswith("%") and REGFAM.get(wr[1:]):
            written.add(REGFAM[wr[1:]])
        if mn.startswith(("call", "ret", "jmp")):
            break
    if sysv:
        return "sysv"
    if ms or msarg:
        return "ms_abi"
    return None


def abi_mismatches(t, b, spans, stats):
    """[(name, target guess, built guess, built addr, target addr)] for placed (non-exact) functions."""
    out = []
    for u, s in stats.items():
        if "tstart" not in s:
            continue
        i, j, name, lib, addr, asm = spans[u]
        if asm:  # hand-written assembly has no compiler prologue to read
            continue
        ga = abi_guess([x[2] for x in t[s["tstart"]:s["tstart"] + ABI_WINDOW]])
        gb = abi_guess([x[2] for x in b[i:min(j, i + ABI_WINDOW)]])
        if ga and gb and ga != gb:
            out.append((name, ga, gb, addr, t[s["tstart"]][0]))
    return out


def lib_totals(spans, stats):
    agg = collections.defaultdict(lambda: [0, 0])
    for u, s in stats.items():
        agg[spans[u][3]][0] += s["t"]
        agg[spans[u][3]][1] += s["b"]
    return agg


# AutoGen glue: its size follows the library set (constructor calls), not the module's own source
AUTOGEN = {"ProcessLibraryConstructorList", "ProcessLibraryDestructorList", "ProcessModuleEntryPointList",
           "ProcessModuleUnloadList", "_ModuleEntryPoint"}


def gap_hint(t, g, e, strings):
    """Source files (ASSERT __FILE__ strings) and the first other string a target region references."""
    files, other = [], None
    for x in range(g, e):
        m = re.search(r"#\s*0x([0-9a-f]+)", t[x][2])
        s = strings(int(m[1], 16)) if m else None
        if not s:
            continue
        if re.fullmatch(r"[\w.-]+\.(c|h|nasm|S)", s):
            if s not in files:
                files.append(s)
        elif other is None:
            other = s
    return " ".join(files) + (f" {other!r}" if other else "")


def snippet(w, t, i1, i2, strings, head=12, tail=10):
    """The first `head` raw target instructions of a run, then only its calls and string references."""
    for x in range(i1, min(i2, i1 + head)):
        w(f"     {t[x][0]:#8x}  {annotate(t[x][2], strings)}\n")
    rest = [x for x in range(i1 + head, i2) if t[x][2].startswith("call") or "; '" in annotate(t[x][2], strings)]
    if i2 - i1 > head:
        w(f"     ... ({i2 - i1 - head} more; calls and strings among them:)\n" if rest else
          f"     ... ({i2 - i1 - head} more)\n")
    for x in rest[:tail]:
        w(f"     {t[x][0]:#8x}  {annotate(t[x][2], strings)}\n")


def report(label, t, b, units, strings, top, fh, data_ptrs=()):
    to, bo, cto, cbo = multiset(t, b)
    spans, stats, unattr, nanch = analyse(t, b, units, data_ptrs)
    seq_t = sum(s["t"] for s in stats.values())
    seq_b = sum(s["b"] for s in stats.values())
    un_t = sum(e - g for g, e in unattr)
    own_lib = label.split("@")[0] + ".lib"
    own = [u for u in stats if spans[u][3] == own_lib and spans[u][2] not in AUTOGEN]
    own_t, own_b = sum(stats[u]["t"] for u in own), sum(stats[u]["b"] for u in own)
    w = fh.write
    w(f"# {label}\n")
    w(f"totals    target {len(t)} insns, built {len(b)} insns, delta {len(t) - len(b):+d}\n")
    w(f"multiset  target-only {to}, built-only {bo}, net {to - bo:+d}\n")
    w(f"sequence  {nanch}/{len(spans)} built functions anchored exactly; in gaps target-only {seq_t}, "
      f"built-only {seq_b}; unattributed target code {un_t} insns in {len(unattr)} gaps\n")
    w(f"split     module's own functions ({own_lib}, AutoGen excluded): target-only {own_t}, built-only {own_b}, "
      f"net {own_t - own_b:+d}; library closure (library functions, AutoGen, unattributed gaps): "
      f"net {seq_t - seq_b - own_t + own_b + un_t:+d}\n\n")
    w("most over-represented masked instructions, target-only (count):\n  ")
    w(", ".join(f"{k} ({v})" for k, v in cto.most_common(12)) + "\n")
    w("most over-represented masked instructions, built-only (count):\n  ")
    w(", ".join(f"{k} ({v})" for k, v in cbo.most_common(12)) + "\n\n")
    w("by library (target-only / built-only in gaps):\n")
    for lib, (a, c) in sorted(lib_totals(spans, stats).items(), key=lambda x: -(x[1][0] + x[1][1])):
        if a or c:
            w(f"  {lib:40} {a:6} {c:6}  net {a - c:+d}\n")
    w("\nfunctions by net target-only (t-only, b-only, built addr, target range):\n")
    ranked = sorted(stats.items(), key=lambda x: -(x[1]["t"] - x[1]["b"]))
    for u, s in ranked[:top]:
        if s["t"] == 0 and s["b"] == 0:
            break
        i, j, name, lib, addr, asm = spans[u]
        tr = s["trange"]
        trs = (tr if isinstance(tr, str) else
               f"t:{tr[0]:#x}-{tr[1]:#x}" if tr else "?")
        w(f"  {name:42} {s['t']:5} {s['b']:5}  net {s['t'] - s['b']:+5d}  b:{addr:#x} ({j - i} insns)  {trs}  [{lib}]\n")
    w("\nfunctions most over-represented in our build (net built-only):\n")
    tmask = [x[1] for x in t]
    for u, s in sorted(stats.items(), key=lambda x: x[1]["t"] - x[1]["b"])[:max(5, top // 2)]:
        if s["b"] <= s["t"]:
            break
        i, j, name, lib, addr, asm = spans[u]
        # Before calling it over-emitted, search the whole target for its masked byte sequence: a full
        # match means the function IS in the image (mis-attributed to the wrong gap), not over-emitted.
        nmask = [b[k][1] for k in range(i, j)]
        run, at = masked_run(nmask, tmask)
        note = (f"  -- PRESENT in target @ {t[at][0]:#x} (masked byte-identical): mis-attributed, NOT over-emitted"
                if nmask and run == len(nmask) else
                f"  -- partial {run}/{len(nmask)} in target @ {t[at][0]:#x}" if run >= max(4, len(nmask) * 3 // 4) else "")
        w(f"  {name:42} {s['t']:5} {s['b']:5}  net {s['t'] - s['b']:+5d}  b:{addr:#x}  {s['trange'] if isinstance(s['trange'], str) else ''} [{lib}]{note}\n")
    if unattr:
        w("\nunattributed target gaps (no built function placed there), largest first:\n")
        for g, e in sorted(unattr, key=lambda x: x[0] - x[1])[:10]:
            w(f"  t:{t[g][0]:#x}-{t[e - 1][0]:#x}  {e - g} insns  {gap_hint(t, g, e, strings)}\n")
    w("\nlargest target-only runs (raw target instructions; net = run length minus replaced built insns):\n")
    runs = sorted(((r, spans[u][2]) for u, s in stats.items() for r in s["runs"]), key=lambda x: -x[0][0])
    for (net, i1, i2), name in runs[:6]:
        if net < 4:
            break
        w(f"  -- {name}: {i2 - i1} target insns at t:{t[i1][0]:#x} (net {net:+d})\n")
        snippet(w, t, i1, i2, strings)
    for g, e in sorted(unattr, key=lambda x: x[0] - x[1])[:2]:
        if e - g < 8:
            break
        w(f"  -- unattributed gap t:{t[g][0]:#x} ({e - g} insns), first lines:\n")
        snippet(w, t, g, e, strings)
    abi = abi_mismatches(t, b, spans, stats)
    w(f"\nABI check (HEURISTIC, first {ABI_WINDOW} insns of each placed non-exact function; "
      f"exact matches cannot differ): {len(abi)} mismatch(es)\n")
    for name, ga, gb, ba, ta in abi:
        w(f"  ABI: target {ga} / built {gb}  {name}  b:{ba:#x} t:{ta:#x}\n")
    w("\n")
    return dict(nt=len(t), nb=len(b), to=to, bo=bo, st=seq_t, sb=seq_b, ut=un_t, na=nanch, nu=len(spans),
                own_t=own_t, own_b=own_b,
                ranked=ranked, spans=spans, abi=abi)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("modules", nargs="*")
    ap.add_argument("--status")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--abi", action="store_true", help="print only calling-convention mismatches (heuristic)")
    ap.add_argument("--snap", default=SNAP)
    ap.add_argument("--fd", default=FD)
    a = ap.parse_args()
    want = a.modules or (status_modules() if a.all else status_modules(a.status) if a.status else None)
    if not want:
        sys.exit(__doc__)
    work = os.path.join(ROOT, WORK)
    os.makedirs(os.path.join(work, "tgt"), exist_ok=True)
    tmods = target_modules(os.path.join(ROOT, a.fd))
    plan = []
    for spec in want:
        name, _, gp = spec.partition("@")
        cands = [(n, g, pe) for n, g, pe in tmods if n == name and g.startswith(gp.upper())]
        if not cands:
            print(f"{spec:28} not in the target image")
            continue
        n, guid, pe = cands[0]
        efi, mapf = built_paths(n, guid, a.snap)
        if not efi or not mapf or not os.path.exists(mapf):
            print(f"{spec:28} no built .efi/.map (efi={efi} map={mapf})")
            continue
        label = spec.replace("@", "_")
        tefi = os.path.join(work, "tgt", label + ".efi")
        if not os.path.exists(tefi) or open(tefi, "rb").read() != pe:
            open(tefi, "wb").write(pe)
        plan.append((spec, label, pe, tefi, efi, mapf))
    disassemble([(p[3], os.path.join(work, p[1] + ".tgt.s")) for p in plan] +
                [(p[4], os.path.join(work, p[1] + ".built.s")) for p in plan])
    if not a.abi:
        print(f"{'module':24} {'tgt':>6} {'built':>6} | {'ms t-only':>9} {'b-only':>6} {'net':>5} | "
              f"{'own t':>5} {'own b':>5} {'net':>5} | {'closure':>7} | anchored  top net function")
    for spec, label, pe, tefi, efi, mapf in plan:
        t = listing(os.path.join(work, label + ".tgt.s"))
        b = listing(os.path.join(work, label + ".built.s"))
        bpe = open(efi, "rb").read()
        units, data = map_units(mapf)
        b = in_units(b, units)
        tend = target_code_end(pe, bpe, units[-1][0] + units[-1][1])
        if tend is not None:
            t = [x for x in t if x[0] < tend]
        t, tdrop = drop_data(t)
        b, bdrop = drop_data(b)
        with open(os.path.join(work, label + ".txt"), "w") as fh:
            fh.write(f"target {os.path.relpath(tefi, ROOT)}  built {os.path.relpath(efi, ROOT)}  map {os.path.relpath(mapf, ROOT)}\n")
            fh.write(f"code: built {len(units)} map code sections; target code end "
                     f"{'%#x' % tend if tend is not None else 'NOT FOUND (whole .text used, data included)'}; "
                     f"data-like instructions dropped: target {tdrop}, built {bdrop}\n")
            r = report(spec, t, b, units, pe_reader(pe), a.top, fh, code_pointers(pe))
        if a.abi:
            for name, ga, gb, ba, ta in r["abi"]:
                print(f"{spec:28} ABI (heuristic): target {ga} / built {gb}  {name}  b:{ba:#x} t:{ta:#x}")
            continue
        u, s = r["ranked"][0] if r["ranked"] else (None, {"t": 0, "b": 0})
        topf = f"{r['spans'][u][2]} {s['t'] - s['b']:+d}" if s["t"] - s["b"] > 0 else "-"
        print(f"{spec:24} {r['nt']:6} {r['nb']:6} | {r['to']:9} {r['bo']:6} {r['to'] - r['bo']:+5d} | "
              f"{r['own_t']:5} {r['own_b']:5} {r['own_t'] - r['own_b']:+5d} | "
              f"{r['st'] - r['sb'] - r['own_t'] + r['own_b'] + r['ut']:+7d} | {r['na']:4}/{r['nu']:<4}  {topf}"
              + (f"  ABI?{len(r['abi'])}" if r["abi"] else ""))

if __name__ == "__main__":
    main()
