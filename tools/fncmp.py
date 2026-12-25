#!/usr/bin/env python3
"""fncmp.py MODULE FN [snap]: the AUTHORITATIVE per-function comparator (ours).

Every size or exactness claim about a function should be confirmed with this tool. It is byte-grounded
and refuses to guess: clusterdrift / rrdiff / funcmatch / varbeam-sim are HEURISTICS whose claims must
be confirmed here (see tools/README.md).

What it does, and why it is trustworthy
---------------------------------------
* BUILT bounds come from the linker map (authoritative).
* IMAGE bounds come ONLY from INDEPENDENTLY resolved anchors, never chained:
    - the function's own start is a UNIQUE match of the built prologue bytes (reference fields masked)
      in the image .text, AND
    - the previous and next functions (map order) also resolve uniquely, so the window is bounded on
      both sides by their OWN prologues (image end = next function's independently-resolved start).
  If any of these is not uniquely resolvable, it prints UNRESOLVED and refuses to report a delta.
* IDENTITY check (so a same-shape twin cannot pass, e.g. PvUefiQuery vs XenGetInfoHOB): the resolved
  image start must agree with the built function on called-ness, and when the function is called, a
  built caller's corresponding image call must point at the resolved start. If the built function is
  UNCALLED but the resolved image slot IS called (or vice versa), the image slot is a different
  function -> the function is reported ABSENT from the image.
* VERDICT on RELOCATED bytes: raw bytes are compared instruction by instruction. Only the
  rip-relative displacement and the call/branch rel32 fields are normalised, by resolving their
  TARGETS and checking the targets correspond (same callee identity for code; same bytes for data);
  nothing else is masked. A byte difference anywhere else is a real divergence. Reports own-size
  delta, the first divergent instruction pair, and the full per-instruction diff.

Hardening (lane6 review): branch targets are re-derived from the .efi rel bytes and rip targets from
the operand displacement, so a stale .s annotation cannot produce a false bt==tt; load_module also
warns if a .s is older than its .efi.

Identity hardening (lane1, after two silent EXACTs in SecurityStubDxe):
 - CALLEE IDENTITY: a call/jmp out of the function is checked even when its bytes are identical or its
   target address is the same: the image may hold a DIFFERENT function at that address (our
   AllocatePages vs the image's AllocateRuntimePages, both at 0x2d83). The callee's own independently
   resolved image start must be the image target (else its masked prologue must match there).
 - VERIFIED MASKING: a masked prologue match (start resolution, callee_at) also checks the masked fields
   (call targets recursively, intra-function branches, data), so same-shape lookalikes that differ only
   in a call target (AllocatePages vs AllocatePool) no longer match.
 - PER-GLOBAL OFFSET CENSUS: a rip reference into a sized map global must move by the same amount as
   the strict majority of all references to that global; zero-filled .bss can't show a wrong field by
   content (the Pkcs7 inline-asm mRequestWrapper offsets that were all 4 low).
 Synthetic fixtures for both in tools/fncmp_test.py.

Known limitations (reported honestly as UNRESOLVED or a categorised DIFF, never a silent wrong EXACT):
 - a lea to a relocated OFFSET TABLE whose base lands at a different sub-word alignment can't always be
   re-aligned, so it reads DIFF even when the body is +0x0 byte-exact (the sweep flags these as a data
   tool-limitation, not a failure);
 - a function whose prologue is non-unique AND has no resolvable caller, or whose neighbour mis-resolves
   (e.g. tiny crypt twins), reads UNRESOLVED -- fncmp refuses rather than guess.

Usage: python3 -I tools/fncmp.py <MODULE> <FN> [snap]
Requires `make asmdiff MOD=<MODULE>` first (uses out/<snap>/diff/<MODULE>.{tgt,built}.s and the .efi).
Sweep all functions: tools/fncmp_sweep.py. Regression fixtures: tools/fncmp_test.py.
"""
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("gapaudit", os.path.join(HERE, "gapaudit.py"))
ga = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ga)

SNAP_DEFAULT = "clang-llvmorg-24-init-211-g4584a648-1"
LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")
PROLOGUE_INSNS = 6          # instructions of prologue used to resolve the image start
IMMSUF = {"b": 1, "w": 2, "l": 4, "q": 4}   # AT&T size suffix -> immediate byte width (imm32 for q)


def load_insns(path):
    """Ordered [(addr, ilen, text, kind, target)] for a .text objdump (-d --no-show-raw-insn) listing.
    kind: 'branch' (call/jmp/jcc to 0xT), 'rip' (mem ref 0xN(%rip) resolved to # 0xT), or None.
    ilen is this insn's byte length (next addr - addr); the last insn's ilen is filled by the caller
    range. target is the absolute objdump address referenced, or None."""
    raw = []
    for ln in open(path):
        m = LINE.match(ln)
        if not m:
            continue
        addr = int(m[1], 16)
        full = m[2].rstrip()
        raw.append((addr, full))
    out = []
    for i, (addr, full) in enumerate(raw):
        ilen = (raw[i + 1][0] - addr) if i + 1 < len(raw) else 1
        bare = re.sub(r"\s+#.*$", "", full).strip()
        mnem = bare.split()[0] if bare else ""
        kind, target = None, None
        # branch: callq/jmpq/jCC 0xTARGET <...> -- the operand 0xADDR is the (provisional) absolute
        # target; load_module re-derives it from the .efi rel bytes so a stale .s cannot mislead.
        mb = re.match(r"(callq?|jmpq?|j[a-z]+|loop\w*)\s+0x([0-9a-f]+)\b", bare)
        # rip-relative: compute the target from the OPERAND displacement N(%rip), NOT the trailing
        # comment (which for `op $imm, N(%rip)` is `# imm = ...`, the immediate, not the target).
        mr = re.search(r"(-?0x[0-9a-f]+)\(%rip\)", bare)
        if mb and mnem not in ("ret", "retq"):
            kind, target = "branch", int(mb[2], 16)
        elif mr:
            kind, target = "rip", (addr + ilen + int(mr[1], 16)) & 0xFFFFFFFFFFFFFFFF
        out.append([addr, ilen, full, bare, mnem, kind, target])
    return out


def rederive_branch_targets(insns, pe):
    """Set each branch's target from the .efi rel bytes (target = addr + ilen + rel), so the verdict is
    self-consistent from the binary and a stale .s annotation cannot produce a false bt==tt."""
    for x in insns:
        if x[5] != "branch":
            continue
        b = insn_bytes(pe, x[0], x[1])
        if b is None or len(b) != x[1]:
            continue
        if x[1] >= 5:
            rel = _struct.unpack("<i", b[-4:])[0]
        elif x[1] == 2:
            rel = _struct.unpack("<b", b[-1:])[0]
        else:
            continue
        x[6] = (x[0] + x[1] + rel) & 0xFFFFFFFFFFFFFFFF


import struct as _struct


def field_span(bb, addr, ilen, kind, target):
    """(offset, width) of the rip-disp32 / rel field inside the instruction's bytes, located by VALUE:
    for any rip-relative or near branch, the encoded displacement == target - (addr + ilen), so we find
    exactly where that signed LE value sits (4 bytes, or 1 for a rel8 short branch). This decodes no
    opcode/imm forms and so cannot be fooled by imm8-vs-imm32 grp1 encodings. None if not locatable."""
    if kind not in ("branch", "rip") or target is None or bb is None or len(bb) != ilen:
        return None
    disp = (target - (addr + ilen)) & 0xFFFFFFFFFFFFFFFF
    if kind == "branch" and ilen <= 3:                      # rel8 short branch: last byte
        d8 = (target - (addr + ilen)) & 0xFF
        return (ilen - 1, 1) if bb[-1] == d8 else None
    d32 = disp & 0xFFFFFFFF
    want = _struct.pack("<i", _struct.unpack("<i", _struct.pack("<I", d32))[0])
    # search for the 4-byte LE displacement; prefer the position nearest the end (disp precedes any imm,
    # but for branches it is last) that is not inside the opcode (offset >= 1)
    hits = [o for o in range(1, ilen - 3) if bb[o:o + 4] == want]
    if not hits:
        return None
    # branches: the rel32 is the last 4 bytes; rip: the disp is the last 4 unless a trailing immediate,
    # so the FIRST hit at/after the modrm is the disp. Take the last hit for branches, first for rip.
    off = hits[-1] if kind == "branch" else hits[0]
    return (off, 4)


def section_bytes(pe, name_hint=".text"):
    base, secs = ga.pe_sections(pe)
    # .text is the first code section; return (base, va, raw bytes)
    vs, va, rs, ro = secs[0]
    return base, va, pe[ro:ro + min(vs, rs)]


def insn_bytes(pe, addr, ilen):
    o = ga.file_off(pe, addr)
    return pe[o:o + ilen] if o is not None else None


def read_data(pe, addr, n=24):
    o = ga.file_off(pe, addr)
    return pe[o:o + n] if o is not None else None


def read_cstr(pe, addr):
    """ASCII or UTF-16LE string bytes at addr up to the terminator (for comparing string targets)."""
    o = ga.file_off(pe, addr)
    if o is None:
        return None
    blob = pe[o:o + 512]
    z = blob.find(b"\x00\x00") if (len(blob) > 1 and blob[1] == 0) else blob.find(b"\x00")
    return blob[:z] if z >= 0 else blob


def masked_prologue(bpe, insns, start_idx, k):
    """(bytes, [field offsets]) for k instructions of the built function starting at start_idx, with
    rip/branch displacement fields zeroed so a relocated copy still matches."""
    buf = bytearray()
    for j in range(start_idx, min(start_idx + k, len(insns))):
        a, ilen, full, bare, mnem, kind, tgt = insns[j]
        b = insn_bytes(bpe, a, ilen)
        if b is None or len(b) != ilen:
            break
        off = len(buf)
        buf += b
        fs = field_span(b, a, ilen, kind, tgt)
        if fs:
            for x in range(fs[0], fs[0] + fs[1]):
                buf[off + x] = 0
    return bytes(buf)


def _anchor(needle_bytes, fields):
    """Longest run of non-masked bytes in the needle, as (offset, bytes) -- used as a fast str.find
    key so the field-aware verify only runs at a few candidate positions."""
    masked = [False] * len(needle_bytes)
    for (fo, fl) in fields:
        for x in range(fo, min(fo + fl, len(needle_bytes))):
            masked[x] = True
    best = (0, 0)  # (start, length)
    i = 0
    while i < len(needle_bytes):
        if masked[i]:
            i += 1
            continue
        j = i
        while j < len(needle_bytes) and not masked[j]:
            j += 1
        if j - i > best[1]:
            best = (i, j - i)
        i = j
    off, ln = best
    return off, bytes(needle_bytes[off:off + ln])


def masked_find(haystack, needle_bytes, fields):
    """All offsets where needle matches haystack, zeroing `fields` positions in each candidate too.
    Anchored on the needle's longest unmasked run for speed (C-level bytes.find), then verified."""
    n = len(needle_bytes)
    aoff, akey = _anchor(needle_bytes, fields)
    hits = []
    if len(akey) < 2:                        # degenerate: fall back to a full field-aware scan
        for p in range(0, len(haystack) - n + 1):
            if _match(haystack, p, needle_bytes, fields, n):
                hits.append(p)
        return hits
    i = haystack.find(akey)
    while i != -1:
        p = i - aoff
        if 0 <= p <= len(haystack) - n and _match(haystack, p, needle_bytes, fields, n):
            hits.append(p)
        i = haystack.find(akey, i + 1)
    return hits


def _match(haystack, p, needle_bytes, fields, n):
    cand = bytearray(haystack[p:p + n])
    for (fo, fl) in fields:
        for x in range(fo, fo + fl):
            if x < n:
                cand[x] = 0
    return bytes(cand) == needle_bytes


def prologue_fields(bpe, insns, start_idx, k):
    """field offsets (relative to the prologue start) to mask, matching masked_prologue layout."""
    fields, cur = [], 0
    for j in range(start_idx, min(start_idx + k, len(insns))):
        a, ilen, full, bare, mnem, kind, tgt = insns[j]
        b = insn_bytes(bpe, a, ilen)
        if b is None or len(b) != ilen:
            break
        fs = field_span(b, a, ilen, kind, tgt)
        if fs:
            fields.append((cur + fs[0], fs[1]))
        cur += ilen
    return fields


def resolve_start(bpe, tpe, binsns, tbase, tva, ttext, bidx, fns=None):
    """Resolve FN's image start by a UNIQUE masked-prologue match. The prologue length is grown
    (generic push prologues are not unique at 6 insns) until exactly one image site matches, or until
    growing drops the count to 0 (the function diverges that early and is not uniquely anchorable).
    Returns (addr|None, note). Never chains, never guesses between >1 candidates."""
    prev_hits, prev_k = None, 0
    for k in range(PROLOGUE_INSNS, min(len(binsns) - bidx, 64) + 1, 2):
        needle = masked_prologue(bpe, binsns, bidx, k)
        if len(needle) < 8:
            continue
        fields = prologue_fields(bpe, binsns, bidx, k)
        hits = [h for h in masked_find(ttext, needle, fields)
                if _verify_masked(bpe, tpe, binsns, bidx, k, tbase + tva + h, fns)]
        if len(hits) == 1:
            return tbase + tva + hits[0], f"unique prologue match ({k} insns)"
        if len(hits) == 0:
            # growing overshot into a divergent instruction; the longest matched prologue was still
            # ambiguous (>1) -> cannot anchor uniquely
            return None, (f"ambiguous: {prev_hits} sites at {prev_k} insns, 0 at {k} "
                          "(diverges before becoming unique)")
        prev_hits, prev_k = len(hits), k
    return None, f"prologue matches {prev_hits} image sites even at {prev_k} insns (ambiguous)"


def prologue_hits(bpe, tpe, binsns, tbase, tva, ttext, bidx, fns=None):
    """Image addresses matching FN's masked prologue at the LONGEST prologue length that still had >=1
    hit (the tightest candidate set; 1 element if unique). Used by resolve_between to pick the candidate
    that falls between two independently-resolved neighbours when the prologue alone is ambiguous."""
    best = []
    for k in range(PROLOGUE_INSNS, min(len(binsns) - bidx, 64) + 1, 2):
        needle = masked_prologue(bpe, binsns, bidx, k)
        if len(needle) < 8:
            continue
        fields = prologue_fields(bpe, binsns, bidx, k)
        hits = [h for h in masked_find(ttext, needle, fields)
                if _verify_masked(bpe, tpe, binsns, bidx, k, tbase + tva + h, fns)]
        if len(hits) == 0:
            break
        best = [tbase + tva + h for h in hits]
        if len(hits) == 1:
            break
    return best


def resolve_between(ctx, bi):
    """Position anchor: when FN's prologue is ambiguous and no caller resolves it, but its map
    neighbours DO resolve independently (prologue/caller, never themselves via between), FN's image
    start is the UNIQUE ambiguous-prologue candidate lying strictly between them. Map order == image
    order (~100% agreement), so exactly one candidate in (prev_img, next_img) is FN. Refuses if zero or
    >1 candidates fall in the window (never guesses)."""
    fns = ctx["fns"]
    prv = resolve_entry(ctx, bi - 1, use_between=False)[0] if bi > 0 else None
    nxt = resolve_entry(ctx, bi + 1, use_between=False)[0] if bi + 1 < len(fns) else None
    if prv is None or nxt is None or not (prv < nxt):
        return None, "neighbours not both independently resolved"
    A_blt = fns[bi][0]
    cands = prologue_hits(ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["tbase"], ctx["tva"], ctx["ttext"],
                          ctx["bpos"][A_blt], ctx["fns"])
    inwin = [c for c in cands if prv < c < nxt]
    if len(inwin) == 1:
        return inwin[0], f"position between resolved neighbours 0x{prv:x} and 0x{nxt:x}"
    return None, f"{len(inwin)} of {len(cands)} prologue candidates in ({prv:#x},{nxt:#x})"


def resolve_via_caller(A_blt, bpe, tpe, binsns, tinsns, fns, bpos):
    """Call-target anchor (lane1's XenDetected->0x1793d method): when the prologue is ambiguous (a
    function that diverges early), resolve the image start from a CALLER whose own prologue IS unique.
    The caller's n-th call targets FN in built; its n-th call in the image targets FN's image start.
    Confirmed by matching FN's masked prologue at the resolved address. Independent of chaining."""
    tbase, tva, ttext = section_bytes(tpe)
    bidx_by_addr = {x[0]: i for i, x in enumerate(binsns)}
    fstarts = sorted(a for a, s, n in fns)
    def fn_start_containing(addr):
        import bisect
        i = bisect.bisect_right(fstarts, addr) - 1
        return fstarts[i] if i >= 0 else None
    # every built call site that targets FN
    for i, x in enumerate(binsns):
        if x[5] == "branch" and x[6] == A_blt and x[4].startswith("call"):
            cstart = fn_start_containing(x[0])
            if cstart is None or cstart not in bpos:
                continue
            csize = next((s for a, s, n in fns if a == cstart), 0)
            cj = bpos[cstart]
            c_img, cnote = resolve_start(bpe, tpe, binsns, tbase, tva, ttext, cj, fns)
            if c_img is None:
                continue
            # index of this call among the caller's calls (in built body order)
            bcalls = [k for k, y in enumerate(binsns)
                      if cstart <= y[0] < cstart + csize and y[5] == "branch" and y[4].startswith("call")]
            if i not in bcalls:
                continue
            n = bcalls.index(i)
            # the caller's image calls, in order; take the n-th
            timgpos = {y[0]: k for k, y in enumerate(tinsns)}
            # find caller image insns: from c_img up to the next resolved boundary is unknown; use a
            # generous window of the caller's built size, which is enough to reach its n-th call
            tcalls = [y for y in tinsns if c_img <= y[0] < c_img + csize + 0x40
                      and y[5] == "branch" and y[4].startswith("call")]
            if n >= len(tcalls):
                continue
            cand = tcalls[n][6]
            # confirm FN's own masked prologue sits at cand
            if callee_at(A_blt, cand, bpe, tpe, binsns, bpos, fns):
                return cand, f"call-target anchor via {fn_start_name(fns,cstart)} (prologue-confirmed)"
    return None, "no resolvable caller"


def fn_start_name(fns, addr):
    for a, s, n in fns:
        if a == addr:
            return n
    return "?"


def called_count(insns, addr):
    return sum(1 for x in insns if x[5] == "branch" and x[6] == addr and x[4].startswith("call"))


def load_module(mod, snap):
    """Load everything once for a module; returns a context reused across many compare() calls."""
    d = f"out/{snap}"
    tpath, bpath, mpath = f"{d}/diff/{mod}.tgt.s", f"{d}/diff/{mod}.built.s", f"{d}/{mod}.map"
    befi, tefi = f"{d}/{mod}.efi", f"{d}/diff/tgt/{mod}.efi"
    for p in (tpath, bpath, mpath, befi, tefi):
        if not os.path.exists(p):
            raise FileNotFoundError(f"missing {p}: run `make asmdiff MOD={mod}` first")
    # staleness guard (lane6): a .s older than its .efi could desync rel/disp text from the bytes
    for s, e in ((bpath, befi), (tpath, tefi)):
        if os.path.getmtime(s) < os.path.getmtime(e):
            sys.stderr.write(f"WARNING: {s} is older than {e}; re-run `make asmdiff MOD={mod}` "
                             "(targets are re-derived from the .efi, but boundaries come from the .s).\n")
    bpe, tpe = open(befi, "rb").read(), open(tefi, "rb").read()
    fns = sorted((a, s, n) for a, s, n, lib, isasm in ga.map_units(mpath)[0])
    binsns, tinsns = load_insns(bpath), load_insns(tpath)
    rederive_branch_targets(binsns, bpe)
    rederive_branch_targets(tinsns, tpe)
    tbase, tva, ttext = section_bytes(tpe)
    bpos = {x[0]: i for i, x in enumerate(binsns)}
    return dict(mod=mod, snap=snap, bpe=bpe, tpe=tpe, fns=fns, binsns=binsns, tinsns=tinsns,
                tbase=tbase, tva=tva, ttext=ttext, bpos=bpos, idx={n: i for i, (a, s, n) in enumerate(fns)},
                fidx={a: i for i, (a, s, n) in enumerate(fns)}, dsyms=data_symbols(mpath, fns))


def resolve_entry(ctx, i, use_between=True):
    """(image addr|None, note) for the i-th map function (ADDRESS-indexed, so a duplicated symbol name
    cannot pick the wrong instance), by unique prologue, else call-target anchor, else (use_between)
    position between two independently-resolved neighbours. No chaining. Cached by (built address,
    use_between). The use_between=False path is what resolve_between uses for neighbours, so a
    between-resolution never rests on another between-resolution (no recursion)."""
    if i is None or i < 0 or i >= len(ctx["fns"]):
        return None, "no such entry"
    A_blt = ctx["fns"][i][0]
    cache = ctx.setdefault("_cache", {})
    key = (A_blt, use_between)
    if key in cache:
        return cache[key]
    if A_blt not in ctx["bpos"]:
        cache[key] = (None, "not in disasm")
        return cache[key]
    a, note = resolve_start(ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["tbase"], ctx["tva"], ctx["ttext"],
                            ctx["bpos"][A_blt], ctx["fns"])
    if a is None:
        a2, n2 = resolve_via_caller(A_blt, ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["tinsns"],
                                    ctx["fns"], ctx["bpos"])
        if a2 is not None:
            a, note = a2, n2
    if a is None and use_between:
        a3, n3 = resolve_between(ctx, i)
        if a3 is not None:
            a, note = a3, n3
    cache[key] = (a, note)
    return cache[key]


def resolve_named(ctx, name):
    """Resolve the first map entry with this name (for the name-unique callee/twin checks)."""
    return resolve_entry(ctx, ctx["idx"].get(name))


def compare(ctx, fn):
    """Compare the first map entry named `fn` (convenience wrapper over compare_entry)."""
    bi = ctx["idx"].get(fn)
    if bi is None:
        return {"fn": fn, "status": "UNRESOLVED", "note": "not in map", "delta": None,
                "first_div": None, "ndiff": 0, "detail": []}
    return compare_entry(ctx, bi)


def compare_entry(ctx, bi):
    """Compare the bi-th map function (address-indexed). Returns a dict with keys: fn, status
    (EXACT/DIFF/UNRESOLVED/ABSENT), delta, A_blt, L_blt, A_img, L_img, note, b_called, t_called,
    first_div, ndiff, detail."""
    A_blt, L_blt, fn = ctx["fns"][bi]
    r = {"fn": fn, "status": None, "delta": None, "note": "", "first_div": None, "ndiff": 0,
         "detail": [], "A_blt": A_blt, "L_blt": L_blt}
    if A_blt not in ctx["bpos"]:
        r["status"], r["note"] = "UNRESOLVED", "built start not in disasm"
        return r
    A_img, note = resolve_entry(ctx, bi)
    r["A_img"], r["note"] = A_img, note
    b_called = called_count(ctx["binsns"], A_blt)
    r["b_called"] = b_called
    if A_img is not None:
        t_called = called_count(ctx["tinsns"], A_img)
        r["t_called"] = t_called
        if (b_called > 0) != (t_called > 0):
            r["status"] = "ABSENT"
            r["note"] = (f"identity mismatch: built callers={b_called}, image-slot callers={t_called}; "
                         f"image slot 0x{A_img:x} is a different function")
            return r
    nxt = ctx["fns"][bi + 1][2] if bi + 1 < len(ctx["fns"]) else None
    nxt_img, nxt_note = resolve_entry(ctx, bi + 1) if nxt else (None, "no next fn")
    prv_img, _ = resolve_entry(ctx, bi - 1) if bi > 0 else (None, "")
    r["next_name"], r["nxt_img"], r["nxt_note"] = nxt, nxt_img, nxt_note
    if A_img is None or nxt_img is None or A_img >= nxt_img:
        r["status"] = "UNRESOLVED"
        if A_img is None:
            r["note"] = f"own prologue: {note}"
        elif nxt_img is None:
            r["note"] = f"next fn {nxt} unresolved: {nxt_note}"
        else:
            r["note"] = f"resolved start 0x{A_img:x} >= next 0x{nxt_img:x}"
        return r
    # both neighbours must bracket this fn in image-address order (order agreement is ~100%); a
    # prologue that matched a wrong site breaks monotonicity -> refuse rather than report a bogus delta.
    if prv_img is not None and prv_img >= A_img:
        r["status"] = "UNRESOLVED"
        r["note"] = f"prev resolves to 0x{prv_img:x} >= this 0x{A_img:x} (non-monotonic; suspect prologue match)"
        return r
    # next-fn reliability (v3): if the NEXT function's own resolution is non-monotonic with the fn after
    # it (nxt_img >= resolve(bi+2)), the next fn mis-resolved -- a tiny twin prologue cross-matched -- so
    # its start is an unreliable END bound for FN. Refuse rather than report a bogus delta (e.g.
    # JumpToKernel, bounded by FallbackEmulationEnabled which resolves past its own successor StrCaseCmp).
    if bi + 2 < len(ctx["fns"]):
        nxt2_img, _ = resolve_entry(ctx, bi + 2)
        if nxt2_img is not None and nxt_img >= nxt2_img:
            r["status"] = "UNRESOLVED"
            r["note"] = (f"next fn {nxt} resolved 0x{nxt_img:x} >= its own successor 0x{nxt2_img:x} "
                         "(non-monotonic; next-fn mis-resolved, unreliable end bound)")
            return r
    # implausible window: a function's image size is ~ its built size; if the next-fn prologue matched
    # a far site the window balloons. Refuse rather than report a nonsense delta.
    L_img_chk = nxt_img - A_img
    if L_img_chk > 2 * L_blt + 0x40 or L_blt > 2 * L_img_chk + 0x40:
        r["status"] = "UNRESOLVED"
        r["note"] = (f"implausible image window 0x{L_img_chk:x} vs built 0x{L_blt:x} "
                     f"(next fn {nxt} likely mis-resolved to 0x{nxt_img:x})")
        return r
    L_img_win = nxt_img - A_img
    bseg = [x for x in ctx["binsns"] if A_blt <= x[0] < A_blt + L_blt]
    tseg = [x for x in ctx["tinsns"] if A_img <= x[0] < A_img + L_img_win]
    # trim trailing int3/nop PADDING from both (the map size and the next-fn window can include the
    # inter-function alignment padding, which is not part of the function's code)
    bseg = trim_pad(bseg)
    tseg = trim_pad(tseg)
    # next-fn OVERSPILL guard (v3): when the image window runs past FN because its next fn resolved too
    # late (a tiny twin cross-match), the extra image instructions sit AFTER FN's terminal ret. If every
    # built instruction matches the image prefix (relocated) and FN's last built insn is a ret, the
    # trailing image-only instructions belong to the next function -> trim them; FN's real image size is
    # built's (e.g. PvUefiX509GetTbsCert, whose next PvUefiRequestInPlace resolves +0x20 late).
    if len(tseg) > len(bseg) and bseg and bseg[-1][4] in ("ret", "retq"):
        prov_L_img = tseg[len(bseg) - 1][0] + tseg[len(bseg) - 1][1] - A_img
        if _prefix_exact(bseg, tseg[:len(bseg)], ctx, A_blt, A_img, L_blt, prov_L_img):
            r.setdefault("notes", []).append(
                (len(bseg), bseg[-1], f"next-fn-overspill:{len(tseg) - len(bseg)}:{nxt}:0x{nxt_img:x}"))
            tseg = tseg[:len(bseg)]
    L_blt = (bseg[-1][0] + bseg[-1][1] - A_blt) if bseg else 0
    L_img = (tseg[-1][0] + tseg[-1][1] - A_img) if tseg else 0
    r["L_blt"], r["L_img"], r["delta"] = L_blt, L_img, L_blt - L_img
    exact = True
    for k in range(max(len(bseg), len(tseg))):
        bx = bseg[k] if k < len(bseg) else None
        tx = tseg[k] if k < len(tseg) else None
        if bx is None or tx is None:
            exact = False
            r["detail"].append((k, bx, tx, "insn-count"))
            if r["first_div"] is None:
                r["first_div"] = (k, bx, tx, "instruction count differs")
            continue
        bb = insn_bytes(ctx["bpe"], bx[0], bx[1])
        tb = insn_bytes(ctx["tpe"], tx[0], tx[1])
        if ctx.get("_census") is not None:
            if bx[5] == "rip" and tx[5] == "rip" and bx[4] == tx[4]:
                ctx["_census"].append((bx[6], tx[6]))
            continue
        if bb == tb:
            # identical bytes are NOT proof for a call/jmp out of the function: the same rel32 at the same
            # address can land on a DIFFERENT function in the image (AllocatePages vs AllocateRuntimePages
            # at 0x2d83 in SecurityStubDxe). Check callee identity here too.
            if (bx[5] == "branch" and tx[5] == "branch" and not (A_blt <= bx[6] < A_blt + L_blt)
                    and not callee_identity(ctx, bx[6], tx[6])):
                exact = False
                r["detail"].append((k, bx, tx, "callee-identity"))
                if r["first_div"] is None:
                    r["first_div"] = (k, bx, tx, "callee-identity")
            continue
        ok, why = relocated_equal(bx, tx, bb, tb, ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["tinsns"],
                                  A_blt, A_img, L_blt, L_img, ctx["fns"], ctx["bpos"], ctx)
        if ok:
            if why.startswith("offset-table-rebased"):
                r.setdefault("notes", []).append((k, bx, why))
            continue
        exact = False
        r["detail"].append((k, bx, tx, why))
        if r["first_div"] is None:
            r["first_div"] = (k, bx, tx, why)
    r["ndiff"] = len(r["detail"])
    r["status"] = "EXACT" if (r["delta"] == 0 and exact) else "DIFF"
    return r


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    mod, fn = sys.argv[1], sys.argv[2]
    snap = sys.argv[3] if len(sys.argv) > 3 else SNAP_DEFAULT
    try:
        ctx = load_module(mod, snap)
    except FileNotFoundError as e:
        sys.exit(str(e))
    if fn not in ctx["idx"]:
        sys.exit(f"{fn} not in {mod}.map")
    bi = ctx["idx"][fn]
    r = compare(ctx, fn)
    print(f"# fncmp {mod} {fn}  (snap {snap})")
    print(f"built: 0x{r['A_blt']:x} size 0x{r['L_blt']:x} (map)")
    print(f"image start: {'0x%x'%r['A_img'] if r.get('A_img') else 'UNRESOLVED'} ({r['note']})")
    prev = ctx["fns"][bi - 1][2] if bi > 0 else None
    if prev:
        pa, pn = resolve_entry(ctx, bi - 1)
        print(f"  prev {prev}: {'0x%x'%pa if pa else 'UNRESOLVED'} ({pn})")
    if r.get("next_name"):
        print(f"  next {r['next_name']}: {'0x%x'%r['nxt_img'] if r.get('nxt_img') else 'UNRESOLVED'} ({r['nxt_note']})")
    if "t_called" in r:
        print(f"identity: built callers={r['b_called']}, image-slot callers={r['t_called']} "
              + ("(called-ness agrees)" if r["status"] != "ABSENT" else "MISMATCH"))
    if r["status"] == "ABSENT":
        print(f"IDENTITY MISMATCH: {r['note']}")
        print("VERDICT: ABSENT")
        return
    if r["status"] == "UNRESOLVED":
        print(f"VERDICT: UNRESOLVED ({r['note']}; refusing a delta)")
        return
    delta = r["delta"]
    print(f"image: 0x{r['A_img']:x} size 0x{r['L_img']:x} (bounded by next fn's own prologue, not chained)")
    print(f"OWN-SIZE DELTA: {'+' if delta>=0 else '-'}0x{abs(delta):x}  (built {r['L_blt']} - image {r['L_img']})")
    for (k, bx, why) in r.get("notes", []):
        if why.startswith("offset-table-rebased"):
            d = why.split(":", 1)[1]
            print(f"  NOTE @insn {k} (0x{bx[0]:x} {bx[3]}): lea target shifted by {d} (leading .rodata "
                  "padding differs); the referenced 4-aligned offset table is the same table relocated "
                  "-- a layout residual, not a code difference")
        elif why.startswith("next-fn-overspill"):
            _, n_extra, nxt_nm, nxt_a = why.split(":")
            print(f"  NOTE: trimmed {n_extra} trailing image instruction(s) after FN's terminal ret at "
                  f"0x{bx[0]:x} -- they belong to the next function {nxt_nm} (its prologue resolved late "
                  f"to {nxt_a}, overspilling the window); FN's body matched built exactly")
    if r["status"] == "EXACT":
        print("VERDICT: EXACT (relocated byte-for-byte; own-size 0, every instruction identical or a "
              "normalised rip/call reference to a corresponding target)")
        return
    print(f"VERDICT: DIFF  (own-size delta {'+' if delta>=0 else '-'}0x{abs(delta):x}, "
          f"{r['ndiff']} divergent instruction(s))")
    if r["first_div"]:
        k, bx, tx, why = r["first_div"]
        print(f"first divergence @insn {k}: [{why}]")
        print(f"  built 0x{bx[0]:x}: {bx[2]}" if bx else "  built: <none>")
        print(f"  image 0x{tx[0]:x}: {tx[2]}" if tx else "  image: <none>")
    for (k, bx, tx, why) in r["detail"][:60]:
        bs = f"0x{bx[0]:x} {bx[3]}" if bx else "<none>"
        ts = f"0x{tx[0]:x} {tx[3]}" if tx else "<none>"
        print(f"  [{k:4}] {why:14} | B {bs:40} | I {ts}")


def _prefix_exact(bseg, tseg, ctx, A_blt, A_img, L_blt, L_img):
    """True if every (built, image) instruction pair in the prefix is byte-equal or a relocated match.
    Used by the next-fn overspill guard to confirm built fully matches the image prefix before trimming
    the trailing (next-function) instructions."""
    if len(bseg) != len(tseg):
        return False
    for bx, tx in zip(bseg, tseg):
        bb = insn_bytes(ctx["bpe"], bx[0], bx[1])
        tb = insn_bytes(ctx["tpe"], tx[0], tx[1])
        if bb == tb:
            continue
        ok, _ = relocated_equal(bx, tx, bb, tb, ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["tinsns"],
                                A_blt, A_img, L_blt, L_img, ctx["fns"], ctx["bpos"], ctx)
        if not ok:
            return False
    return True


def relocated_equal(bx, tx, bb, tb, bpe, tpe, binsns, tinsns, A_blt, A_img, L_blt, L_img, fns, bpos, ctx=None):
    """True if bx/tx differ ONLY in a rip/rel reference field AND their resolved targets correspond."""
    def L_blt_g():
        return L_blt
    if bx[1] != tx[1]:
        return False, "length"
    if bx[5] is None or tx[5] is None or bx[5] != tx[5]:
        return False, "non-ref-bytes"
    fb = field_span(bb, bx[0], bx[1], bx[5], bx[6])
    ft = field_span(tb, tx[0], tx[1], tx[5], tx[6])
    if not fb or fb != ft:
        return False, "field-unlocatable"
    # every byte outside the field must be equal
    for i in range(len(bb)):
        if fb[0] <= i < fb[0] + fb[1]:
            continue
        if bb[i] != tb[i]:
            return False, "non-ref-bytes"
    # targets must correspond
    bt, tt = bx[6], tx[6]
    if bt == tt and (bx[5] != "branch" or ctx is None or (A_blt <= bt < A_blt + L_blt)):
        return True, ""                                   # same absolute target (data/label did not move)
    if bx[5] == "branch":
        # a call/jmp out of the function to the SAME address is not proof either: the image may hold a
        # different function there (AllocatePages vs AllocateRuntimePages at 0x2d83) -> identity below
        # intra-function label: same offset within the function on both sides
        if (A_blt <= bt < A_blt + L_blt_g()) and (bt - A_blt == tt - A_img):
            return True, ""
        # call/jmp to another function: the image target must be a COPY of the built callee
        name = fn_name_at(fns, bt)
        if name is not None and (callee_identity(ctx, bt, tt) if ctx is not None
                                 else callee_at(bt, tt, bpe, tpe, binsns, bpos, fns)):
            return True, ""
        # a target that is not a sized map function (an assembler label such as TdVmCallGce inside a
        # bare .text section): identity by its own masked+verified prologue at tt
        if name is None and callee_at(bt, tt, bpe, tpe, binsns, bpos, fns):
            return True, ""
        return False, "branch-target"
    else:  # rip data reference: targets correspond if the referenced data is the same global
        if ctx is not None:
            off_ok = symbol_offset_ok(ctx, bt, tt)
            if off_ok is not None and not off_ok[0]:
                return False, off_ok[1]
        if data_corresponds(bpe, tpe, bt, tt, bx[3]):
            return True, ""
        # v3: a lea to a self-relative offset table whose base is padding-shifted (built `00 cc`,
        # image `00 cc cc cc`) -- same table relocated, a .rodata layout residual, not a code diff.
        if bx[3].split()[0].startswith("lea") and offset_table_rebased(bpe, tpe, bt, tt) is not None:
            d = tt - bt
            return True, f"offset-table-rebased:{'+' if d >= 0 else '-'}0x{abs(d):x}"
        return False, "data-target"


PAD = {"int3", "nop", "nopl", "nopw", "nopq"}


def trim_pad(seg):
    seg = list(seg)
    while seg and seg[-1][4] in PAD:
        seg.pop()
    return seg


def module_span(pe):
    base, secs = ga.pe_sections(pe)
    hi = max((va + max(vs, rs)) for vs, va, rs, ro in secs) if secs else 0
    return base, base + hi


def access_width(bare):
    """Bytes the instruction reads/writes at the memory operand, or 'addr' for lea (address-taken).
    Used so a data reference is compared over exactly the datum it touches, not a fixed window that
    would cross into adjacent globals."""
    mnem = bare.split()[0] if bare else ""
    if mnem.startswith("lea"):
        return "addr"
    if mnem.startswith(("movz", "movs")) and len(mnem) >= 6:   # movzbl/movzwl/movsbq...: source size
        return {"b": 1, "w": 2, "l": 4}.get(mnem[4], 4)
    return {"b": 1, "w": 2, "l": 4, "q": 8}.get(mnem[-1], 8)


def data_corresponds(bpe, tpe, bt, tt, bare):
    """A data reference corresponds if it touches the SAME global. For a sized load/store, the datum
    (access_width bytes) must be byte-equal -- a different scalar value is a real wrong-global (except
    an 8-byte slot that is a relocated module pointer, allowed). For lea (address-taken), a string must
    match exactly; otherwise a 16-byte const window (GUID etc.) must match, allowing relocated pointers."""
    bo, to = ga.file_off(bpe, bt), ga.file_off(tpe, tt)
    if bo is None or to is None:
        return False
    w = access_width(bare)
    if w == "addr":
        bs, ts = read_cstr(bpe, bt), read_cstr(tpe, tt)
        # a real C string: a non-trivial, fully printable, NUL-terminated run (not a jump table that
        # merely begins with a printable byte). Strings must match exactly; else fall to byte compare.
        if bs is not None and len(bs) >= 2 and all(32 <= c < 127 or c in (9, 10, 13) for c in bs):
            return bs == ts
        return _bytes_corresponds(bpe, tpe, bo, to, 16)
    return _bytes_corresponds(bpe, tpe, bo, to, w)


def _bytes_corresponds(bpe, tpe, bo, to, n):
    """Two data windows correspond if equal, or if every difference is a RELOCATED reference:
      - an 8-byte slot holding a module VA on both sides (a relocated pointer), or
      - 4-byte slots that all differ by ONE consistent delta (a relocated jump/offset table, whose
        entries are code-relative and shift by the code move).
    A difference that is neither is a real wrong-global/table."""
    import struct
    bd, td = bpe[bo:bo + n], tpe[to:to + n]
    if bd == td:
        return True
    if len(bd) != n or len(td) != n:
        return False
    blo, bhi = module_span(bpe)
    tlo, thi = module_span(tpe)
    # pass 1: 8-byte module-VA pointer slots
    ptr_ok = True
    i = 0
    while i < n:
        if bd[i] != td[i]:
            s = i - (i % 8)
            if s + 8 > n:
                ptr_ok = False
                break
            bv = struct.unpack_from("<Q", bd, s)[0]
            tv = struct.unpack_from("<Q", td, s)[0]
            if not (blo <= bv < bhi and tlo <= tv < thi):
                ptr_ok = False
                break
            i = s + 8
            continue
        i += 1
    if ptr_ok:
        return True
    # pass 2: 4-byte offset-table slots differing by a single consistent delta
    if n % 4 != 0:
        return False
    deltas = set()
    for s in range(0, n, 4):
        bv = struct.unpack_from("<I", bd, s)[0]
        tv = struct.unpack_from("<I", td, s)[0]
        if bv != tv:
            deltas.add((bv - tv) & 0xFFFFFFFF)
    return len(deltas) == 1


OFFSET_TABLE_MIN = 2            # min entries before an offset-table rebase is trusted (v3)


def _s32(w):
    return w - 0x100000000 if w & 0x80000000 else w


def _table_base(pe, addr, window=8):
    """The 4-aligned start of the offset table a `lea` points AT or just before: the first 4-aligned
    address in [addr, addr+window] whose words begin a run of >= OFFSET_TABLE_MIN plausible self-relative
    .text offsets. This steps past any leading datum (e.g. an L"\\n" the lea also names) and the 0x00/0xcc
    padding (built `00 cc`, image `00 cc cc cc`) without skip-heuristics. None if none qualifies."""
    a = (addr + 3) & ~3
    while a <= addr + window:
        if len(_read_offset_entries(pe, a, maxn=OFFSET_TABLE_MIN)) >= OFFSET_TABLE_MIN:
            return a
        a += 4
    return None


def _read_offset_entries(pe, base, maxn=256):
    """4-byte LE words read from `base` while each is a plausible self-relative .text offset
    (base + signed(word) lands in the module). Bounds the table extent; the consistent-delta check in
    offset_table_rebased is what actually proves correspondence."""
    import struct
    lo, hi = module_span(pe)
    out = []
    a = base
    for _ in range(maxn):
        oo = ga.file_off(pe, a)
        if oo is None or oo + 4 > len(pe):
            break
        w = struct.unpack_from("<I", pe, oo)[0]
        tgt = (base + _s32(w)) & 0xFFFFFFFFFFFFFFFF
        if not (lo <= tgt < hi):
            break
        out.append(w)
        a += 4
    return out


def offset_table_rebased(bpe, tpe, bt, tt):
    """A `lea` whose target is a 4-aligned self-relative OFFSET TABLE preceded by leading padding of
    DIFFERENT length on each side (built `00 cc`, image `00 cc cc cc`): the table BASE sits at a
    different sub-alignment, so the lea displacement differs and the raw window is misaligned, but the
    table CONTENT is the same table relocated. Returns the base shift (image_base - built_base, as a
    masked u32) when both sides are such a table with >= OFFSET_TABLE_MIN entries, equal count, and
    EVERY entry differs by exactly that shift; else None.

    Tight by construction: for a `.long label - table_base` table whose code is byte-exact at the same
    RVA, entry_built - entry_image == table_base_image - table_base_built, so the single permitted
    per-entry delta is the base shift computed INDEPENDENTLY from the padding skip -- a coincidental or
    genuinely-different table cannot satisfy it (the entries are not fitted to a free delta)."""
    bb, tb = _table_base(bpe, bt), _table_base(tpe, tt)
    if bb is None or tb is None:
        return None
    shift = (tb - bb) & 0xFFFFFFFF
    be, te = _read_offset_entries(bpe, bb), _read_offset_entries(tpe, tb)
    if len(be) < OFFSET_TABLE_MIN or len(be) != len(te):
        return None
    for b, t in zip(be, te):
        if ((b - t) & 0xFFFFFFFF) != shift:
            return None
    return shift


def fn_name_at(fns, addr):
    for a, s, n in fns:
        if a <= addr < a + s:
            return n if a == addr else None
    return None


def callee_at(bt, tt, bpe, tpe, binsns, bpos, fns=None, depth=2):
    """The image target tt is a COPY of the built callee that starts at bt: compare the built callee's
    masked prologue with the image bytes at tt (same fields zeroed). Direct identity -- does not
    require the callee to be globally unique in the image, only that tt holds that callee's code."""
    bj = bpos.get(bt)
    if bj is None:
        return False
    needle = masked_prologue(bpe, binsns, bj, PROLOGUE_INSNS)
    fields = prologue_fields(bpe, binsns, bj, PROLOGUE_INSNS)
    o = ga.file_off(tpe, tt)
    if o is None:
        return False
    cand = bytearray(tpe[o:o + len(needle)])
    if len(cand) != len(needle):
        return False
    for (fo, fl) in fields:
        for x in range(fo, fo + fl):
            if x < len(cand):
                cand[x] = 0
    if bytes(cand) != needle:
        return False
    return _verify_masked(bpe, tpe, binsns, bj, PROLOGUE_INSNS, tt, fns, depth)


def _verify_masked(bpe, tpe, binsns, j0, k, A_t, fns, depth=2):
    """The masked fields of k built instructions from index j0, laid over the image at A_t, must also
    correspond -- masking alone lets a lookalike through (AllocatePages and AllocatePool are the same
    bytes with only the call target masked). Intra-function branches: same rel. Out-of-function
    branches (even to the same address): the image target holds the same callee (callee_at, recursive
    to `depth`). rip refs: data_corresponds. fns=None keeps the old masked-only behaviour."""
    if fns is None:
        return True
    own = _fn_bounds(fns, binsns[j0][0])
    cur = 0
    for j in range(j0, min(j0 + k, len(binsns))):
        a, ilen, full, bare, mnem, kind, tgt = binsns[j]
        if own and a >= own[0] + own[1]:
            break                                # past the function's end: masked-only, as before
        bb = insn_bytes(bpe, a, ilen)
        if bb is None or len(bb) != ilen:
            break
        fs = field_span(bb, a, ilen, kind, tgt)
        if fs:
            ta = A_t + cur
            tb = insn_bytes(tpe, ta, ilen)
            if tb is None or len(tb) != ilen:
                return False
            raw = tb[fs[0]:fs[0] + fs[1]]
            rel = _struct.unpack("<i", raw)[0] if fs[1] == 4 else _struct.unpack("<b", raw)[0]
            tt = (ta + ilen + rel) & 0xFFFFFFFFFFFFFFFF
            if kind == "branch":
                fb = own
                if fb and fb[0] <= tgt < fb[0] + fb[1]:
                    if tgt - a != tt - ta:
                        return False
                elif depth > 0 and not callee_at(tgt, tt, bpe, tpe, binsns, _bpos(binsns), fns, depth - 1):
                    return False
            elif tgt != tt and not data_corresponds(bpe, tpe, tgt, tt, bare):
                return False
        cur += ilen
    return True


_BPOS, _BOUNDS = {}, {}


def _bpos(binsns):
    k = id(binsns)
    if k not in _BPOS:
        _BPOS[k] = {x[0]: i for i, x in enumerate(binsns)}
    return _BPOS[k]


def _fn_bounds(fns, addr):
    """(start, size) of the built function containing addr, or None."""
    import bisect
    k = id(fns)
    if k not in _BOUNDS:
        _BOUNDS[k] = [a for a, s, n in fns]
    starts = _BOUNDS[k]
    i = bisect.bisect_right(starts, addr) - 1
    if i < 0:
        return None
    a, s, n = fns[i]
    return (a, s) if a <= addr < a + s else None


def callee_identity(ctx, bt, tt):
    """A call/jmp to built function bt corresponds to image target tt iff bt's own independently
    resolved image start IS tt; if bt does not resolve, fall back to callee_at (masked prologue plus
    recursive field verification)."""
    i = ctx["fidx"].get(bt)
    if i is not None:
        r = resolve_entry(ctx, i)[0]
        if r is not None:
            return r == tt
    return callee_at(bt, tt, ctx["bpe"], ctx["tpe"], ctx["binsns"], ctx["bpos"], ctx["fns"])


def data_symbols(mpath, fns):
    """[(addr, size, name)] sized non-function symbols from the linker map (globals in .data/.bss/
    .rodata), address-sorted. Used to tie a rip reference to the global it lands in."""
    sym = re.compile(r"^\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+([A-Za-z_.$][\w.$]*)$")
    fstarts = {a for a, s, n in fns}
    out = []
    for line in open(mpath):
        m = sym.match(line)
        if m:
            a, sz = int(m[1], 16), int(m[2], 16)
            if sz and a not in fstarts and not m[3].startswith("."):
                out.append((a, sz, m[3]))
    return sorted(set(out))


def _data_sym(ctx, addr):
    import bisect
    ds = ctx["dsyms"]
    if "_dstarts" not in ctx:
        ctx["_dstarts"] = [d[0] for d in ds]
    i = bisect.bisect_right(ctx["_dstarts"], addr) - 1
    if i < 0:
        return None
    a, s, n = ds[i]
    return ds[i] if a <= addr < a + s else None


def symbol_census(ctx):
    """{symbol start: Counter(image_target - built_target)} over EVERY aligned rip pair in the module.
    All correct references to one global move by the same amount, whatever field they touch, so a
    reference whose delta disagrees with the global's majority touches a different field/offset --
    zero-filled data (.bss) can't show that by content (the Pkcs7 asm +4 mRequestWrapper offsets)."""
    if "_symcensus" in ctx:
        return ctx["_symcensus"]
    from collections import Counter, defaultdict
    ctx["_census"] = []
    try:
        for bi in range(len(ctx["fns"])):
            compare_entry(ctx, bi)
        pairs = ctx["_census"]
    finally:
        ctx["_census"] = None
    cen = defaultdict(Counter)
    for bt, tt in pairs:
        s = _data_sym(ctx, bt)
        if s is not None:
            cen[s[0]][tt - bt] += 1
    ctx["_symcensus"] = cen
    return cen


def symbol_offset_ok(ctx, bt, tt):
    """None if bt is not inside a known global (no opinion). Else (ok, why): ok iff tt - bt equals the
    strict-majority delta of all references to that global; no strict majority -> not ok (ambiguous)."""
    if ctx.get("_census") is not None:          # census pass in progress: no opinion (no recursion)
        return None
    s = _data_sym(ctx, bt)
    if s is None:
        return None
    c = symbol_census(ctx).get(s[0])
    if not c:
        return None
    (d, n), = c.most_common(1)
    tot = sum(c.values())
    if 2 * n <= tot:
        return False, f"data-offset-ambiguous:{s[2]}"
    if tt - bt != d:
        return False, f"data-offset:{s[2]}+0x{bt - s[0]:x}"
    return True, ""


if __name__ == "__main__":
    main()
