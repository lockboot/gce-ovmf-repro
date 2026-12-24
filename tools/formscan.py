#!/usr/bin/env python3
"""formscan.py: scan non-exact functions for two recurring source-form patterns by INSTRUCTION
FORM, so they can be fixed without reading each function by hand.

  Pattern 1  ASSERT form.  Our ASSERT_EFI_ERROR (Status) emits a DEBUG print of the format string
             "\\nASSERT_EFI_ERROR (Status = %r)\\n" (DebugPrint triple, ~11 insns) before the
             DebugAssert; the image's plain ASSERT (!EFI_ERROR (Status)) emits the DebugAssert only.
             We read the format string through fnbound's string reader on BOTH sides and attribute
             each reference to its enclosing function, then flag a function where our count differs
             from the image's (ours > image = switch ASSERT_EFI_ERROR -> ASSERT (!EFI_ERROR ());
             image > ours = the reverse).  This is the U66-rev-3 lever (commit 0f4f394480).

  Pattern 2  Status polarity.  `== / != EFI_SUCCESS` tests the whole value (ZF: je/jne, sete/setne);
             `EFI_ERROR (Status)` tests the sign bit (SF: js/jns, sets/setns).  In a differing run
             where one side uses a ZF conditional and the other an SF conditional we flag it; our
             code can be switched to match (a polarity change is BEHAVIOUR -- describe it plainly).

  Pattern 3  Parameter order / convention.  The from-scratch reconstructions (GooglePkg: PvUefiLib,
             FallbackEmulationLib, PvUefiRuntime*, and the G-row modules) sometimes carry their
             formal parameters in a different order than the image -- usually a permutation, now and
             then a reversal -- because the original was transcribed from the call-site argument
             loads in instruction order, or from a decompiler that numbers SysV args in MS order.
             We fingerprint each INCOMING argument register by its FIRST concrete use in the body,
             independent of which physical register it is later copied to: a protocol/indirect call
             through `*OFF(%reg)` (token proto@OFF), a memory dereference `OFF(%reg)` at a struct
             offset (mem@OFF), a store of 0 to `(%reg)` (out-pointer, store@OFF), or being handed to
             a call in arg slot N (arg#N).  Reg-to-reg `movq` copies propagate the value; any other
             write clears the register.  We compute the fingerprint map for the image window and for
             our body, then look for a NON-IDENTITY permutation that makes the two agree -- that is a
             wrong parameter order, and the permutation is the fix.  Convention (SysV rdi,rsi,rdx,rcx,
             r8,r9 vs MS/EFIAPI rcx,rdx,r8,r9) is inferred from whether rdi/rsi are read as inputs.
             Fix = reorder the signature + every call site + the null-check (to keep the branchless
             pairing), callers and callees consistent, in one commit per group (e.g. G76/G115-G116).

Pairing and the differing runs come from verify-lead (fnbound bounds + the masked-run anchor), so the
scanner adds no new pairing logic.  A function flagged here is a CANDIDATE: confirm each fix with a
full build + `make metrics` and an exact-set check, in order of how many modules it touches (printed).

Usage:
  python3 -I tools/formscan.py [Module[@GUID8] ...]      # default: all DIFF modules in compare.txt
  python3 -I tools/formscan.py --pattern 1|2 [Module...] # only one pattern
"""
import bisect
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


vl = _load("verify-lead")
ga = vl.ga
fb = vl.fb

AEE = "ASSERT_EFI_ERROR (Status"          # the ASSERT_EFI_ERROR DEBUG format string (substring)
ZF = {"je", "jne", "sete", "setne", "cmove", "cmovne", "jz", "jnz"}   # == / != test (zero flag)
SF = {"js", "jns", "sets", "setns", "cmovs", "cmovns"}                # EFI_ERROR sign-bit test
_RIPC = re.compile(r"#\s*0x([0-9a-f]+)")
_EDX = re.compile(r"movl?\s+\$0x([0-9a-f]+),\s*%edx$")
_MNEM = re.compile(r"^([a-z][a-z0-9]*)")


def ripc(text):
    m = _RIPC.search(text)
    return int(m[1], 16) if m else None


def diff_modules(cmp_txt):
    out = []
    for line in open(cmp_txt):
        p = line.split()
        if len(p) >= 2 and p[1] == "DIFF":
            out.append(p[0])
    return out


def funcof(starts, ends, names):
    """addr -> enclosing function name, via a sorted start table."""
    def f(addr):
        k = bisect.bisect_right(starts, addr) - 1
        if 0 <= k and addr < ends[k]:
            return names[k]
        return None
    return f


def assert_line_after(insns, idx):
    """The DebugAssert __LINE__ (movl $N,%edx) within the next ~12 instructions after idx, else None."""
    for a, mn, text in insns[idx + 1:idx + 13]:
        m = _EDX.match(text.split("#")[0].strip())
        if m:
            return int(m[1], 16)
        if mn.startswith(("ret", "jmp")):
            break
    return None


def aee_sites(insns, reader, fof):
    """{function: [__LINE__ or addr]} for every ASSERT_EFI_ERROR format-string reference."""
    out = {}
    for i, (a, mn, text) in enumerate(insns):
        rt = ripc(text)
        if rt is None:
            continue
        s = reader(rt)
        if not s or AEE not in s:
            continue
        fn = fof(a)
        if fn is None:
            continue
        ln = assert_line_after(insns, i)
        out.setdefault(fn, []).append(ln if ln is not None else a)
    return out


def mnem(n1_text):
    m = _MNEM.match(n1_text)
    return m[1] if m else ""


def polarity_flags(nontrivial):
    """Replace runs where one side uses a ZF conditional and the other an SF conditional."""
    flags = []
    for tag, ti, bi in nontrivial:
        tset = {mnem(x) for x in ti}
        bset = {mnem(x) for x in bi}
        t_zf, t_sf = tset & ZF, tset & SF
        b_zf, b_sf = bset & ZF, bset & SF
        # image sign-test, ours zero-test (ours == EFI_SUCCESS, image EFI_ERROR) or the reverse
        if (t_sf and b_zf and not t_zf) or (t_zf and b_sf and not b_zf):
            flags.append((sorted(t_zf | t_sf), sorted(b_zf | b_sf), ti, bi))
    return flags


# ---------------------------------------------------------------- Pattern 3: parameter order

ARG_SYSV = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]
ARG_MS = ["rcx", "rdx", "r8", "r9"]
_SUB = {
    "eax": "rax", "ebx": "rbx", "ecx": "rcx", "edx": "rdx", "esi": "rsi", "edi": "rdi",
    "ebp": "rbp", "esp": "rsp", "ax": "rax", "bx": "rbx", "cx": "rcx", "dx": "rdx",
    "si": "rsi", "di": "rdi", "bp": "rbp", "sp": "rsp",
    "al": "rax", "bl": "rbx", "cl": "rcx", "dl": "rdx", "sil": "rsi", "dil": "rdi",
    "bpl": "rbp", "spl": "rsp", "ah": "rax", "bh": "rbx", "ch": "rcx", "dh": "rdx",
}
for _n in range(8, 16):
    for _s in ("", "d", "w", "b"):
        _SUB[f"r{_n}{_s}"] = f"r{_n}"
CALLERSAVED = {"rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11"}

_MEM = re.compile(r"(-?0x[0-9a-f]+)?\(%(r[a-z0-9]+)(?:,%r[a-z0-9]+(?:,\d+)?)?\)")
_PROTO = re.compile(r"call[a-z]*\s+\*(-?0x[0-9a-f]+)?\(%(r[a-z0-9]+)\)")
_MOVRR = re.compile(r"^mov[a-z]?\s+%([a-z0-9]+),\s*%([a-z0-9]+)$")
_STORE0 = re.compile(r"^(?:and[a-z]?\s+\$0x0|mov[a-z]?\s+\$0x0),\s*(-?0x[0-9a-f]+)?\(%(r[a-z0-9]+)\)$")
_DSTREG = re.compile(r"%([a-z0-9]+)$")


def _r(tok):
    return _SUB.get(tok, tok)


def convention(body):
    """SysV if rdi or rsi is read as an input before being written; else MS (EFIAPI)."""
    for a, mn, text in body[:24]:
        for disp, reg in _MEM.findall(text):
            if _r(reg) in ("rdi", "rsi"):
                return ARG_SYSV
        # a register read as a non-destination source operand
        ops = text.split(None, 1)[1] if " " in text else ""
        srcs = re.findall(r"%([a-z0-9]+)", ops)
        if len(srcs) >= 2 and _r(srcs[0]) in ("rdi", "rsi"):   # AT&T: first operand is a source
            return ARG_SYSV
        m = _MOVRR.match(text)
        if m and _r(m[1]) in ("rdi", "rsi"):
            return ARG_SYSV
    return ARG_MS


def param_fingerprints(body, conv):
    """pos -> first-use token for each incoming arg register, following movq reg,reg copies."""
    regpos = {reg: i for i, reg in enumerate(conv)}   # reg currently holding param position i
    fp = {}

    def claim(pos, tok):
        if pos is not None and pos not in fp:
            fp[pos] = tok

    for a, mn, text in body:
        mp = _PROTO.search(text)
        if mp:
            claim(regpos.get(_r(mp[2])), f"proto@{mp[1] or '0x0'}")
            for r in CALLERSAVED:                       # call clobbers caller-saved
                regpos.pop(r, None)
            continue
        if mn.startswith("call"):
            for slot, ar in enumerate(conv):            # params still live in arg regs at the call
                claim(regpos.get(ar), f"arg#{slot}")
            for r in CALLERSAVED:
                regpos.pop(r, None)
            continue
        ms = _STORE0.match(text)
        if ms:
            claim(regpos.get(_r(ms[2])), f"store@{ms[1] or '0x0'}")
            continue
        for disp, reg in _MEM.findall(text):            # any struct dereference
            rr = _r(reg)
            if rr not in ("rsp", "rbp"):
                claim(regpos.get(rr), f"mem@{disp or '0x0'}")
        mv = _MOVRR.match(text)
        if mv and mv[0].startswith(("movq", "mov ")):   # full-width reg-to-reg copy propagates
            src, dst = _r(mv[1]), _r(mv[2])
            if src in regpos:
                regpos[dst] = regpos[src]
            else:
                regpos.pop(dst, None)
            continue
        md = _DSTREG.search(text)                        # any other write clears the dest reg
        if md and not mn.startswith(("test", "cmp", "push")):
            regpos.pop(_r(md[1]), None)
        if len(fp) >= len(conv):
            break
    return fp


def permutation(img_fp, our_fp, nparams):
    """Greedy bijection matching our params to image params by identical fingerprint.
    Returns order[i] = index of OUR current param that belongs at image position i, or None
    if no non-identity permutation is determined (or fingerprints don't line up)."""
    if len(img_fp) < nparams or len(our_fp) < nparams:
        return None
    used = set()
    order = [None] * nparams
    for i in range(nparams):
        want = img_fp.get(i)
        cand = [j for j in range(nparams) if j not in used and our_fp.get(j) == want]
        if len(cand) != 1:
            # ambiguous or missing -- fall back to identity for this slot if it matches
            if our_fp.get(i) == want and i not in used:
                order[i], = (i,)
                used.add(i)
                continue
            return None
        order[i] = cand[0]
        used.add(cand[0])
    return order if order != list(range(nparams)) else None


def scan_module(mod, patterns):
    info = vl.context(mod)
    units = info["units"]                      # (addr,size,name,lib,asm)
    bstarts = sorted(u[0] for u in units)
    byaddr = {u[0]: u for u in units}
    bnames = [byaddr[s][2] for s in bstarts]
    bends = [byaddr[s][0] + byaddr[s][1] for s in bstarts]
    fof_b = funcof(bstarts, bends, bnames)
    rows = sorted(info["rows"], key=lambda r: r[0])   # (s,e,?,name,conf,...)
    tstarts = [r[0] for r in rows]
    tends = [r[1] for r in rows]
    tnames = [r[3] for r in rows]
    fof_t = funcof(tstarts, tends, tnames)

    aee_b = aee_sites(info["bins"], info["breader"], fof_b) if 1 in patterns else {}
    aee_t = aee_sites(info["tins"], info["treader"], fof_t) if 1 in patterns else {}

    tjoin = info["tjoin1"]
    results = []                                # (fn, pattern, detail)
    for addr, size, fn, lib, asm in sorted(units, key=lambda u: u[0]):
        body = info["bfuncs"][fn][4]
        if not body:
            continue
        if "\n".join(vl.n1(x[2]) for x in body) in tjoin:
            continue                            # exact, skip
        # Pattern 1
        if 1 in patterns:
            nb, nt = len(aee_b.get(fn, [])), len(aee_t.get(fn, []))
            if nb != nt:
                which = "ours ASSERT_EFI_ERROR, image plain ASSERT" if nb > nt \
                    else "image ASSERT_EFI_ERROR, ours plain ASSERT"
                results.append((fn, 1, {"ours": nb, "image": nt, "which": which,
                                        "lines": sorted(x for x in aee_b.get(fn, []) if x and x < 0x20000)}))
        # Pattern 2 / 3 -- need the verify-lead pairing (differing runs, target window)
        if 2 in patterns or 3 in patterns:
            r = vl.verify(info, fn)
            if r["verdict"] in ("PRESENT-AND-EXACT", "MIS-PAIRED"):
                continue
            if 2 in patterns:
                for tcond, bcond, ti, bi in polarity_flags(r.get("nontrivial") or []):
                    results.append((fn, 2, {"image_cond": tcond, "ours_cond": bcond,
                                            "ti": ti[:4], "bi": bi[:4]}))
            if 3 in patterns:
                ts, _te = r.get("twin_range", (None, None))
                if ts is not None:
                    i0 = bisect.bisect_left(info["taddrs"], ts)
                    twin = info["tins"][i0:i0 + len(body)]
                    conv = convention(body)
                    img_fp = param_fingerprints(twin, conv)
                    our_fp = param_fingerprints(body, conv)
                    nparams = 0
                    while nparams < len(conv) and nparams in img_fp and nparams in our_fp:
                        nparams += 1
                    order = permutation(img_fp, our_fp, nparams) if nparams >= 2 else None
                    if order is not None:
                        results.append((fn, 3, {
                            "lib": lib, "conv": "SysV" if conv is ARG_SYSV else "MS",
                            "order": order, "nparams": nparams,
                            "img": [img_fp.get(i) for i in range(nparams)],
                            "our": [our_fp.get(i) for i in range(nparams)]}))
    return results


def main():
    argv = sys.argv[1:]
    patterns = {1, 2, 3}
    if "--pattern" in argv:
        i = argv.index("--pattern")
        patterns = {int(argv[i + 1])}
        del argv[i:i + 2]
    mods = [a for a in argv if not a.startswith("--")]
    if not mods:
        cmp_txt = os.path.join(ga.ROOT, "out", ga.SNAP, "compare.txt")
        mods = diff_modules(cmp_txt)

    all_hits = []                               # (mod, fn, pattern, detail)
    for mod in mods:
        try:
            for fn, pat, detail in scan_module(mod, patterns):
                all_hits.append((mod, fn, pat, detail))
        except Exception as exc:
            print(f"# {mod}: ERROR {exc}", file=sys.stderr)

    # module-impact ranking: how many distinct modules each flagged function name touches
    mods_by_fn = {}
    for mod, fn, pat, _d in all_hits:
        mods_by_fn.setdefault(fn, set()).add(mod)

    titles = {
        1: "Pattern 1  ASSERT_EFI_ERROR vs plain ASSERT",
        2: "Pattern 2  status polarity (== EFI_SUCCESS / ZF  vs  EFI_ERROR / SF)",
        3: "Pattern 3  parameter order / convention (permutation of our formals vs the image)",
    }
    for pat in sorted(patterns):
        hits = [h for h in all_hits if h[2] == pat]
        print(f"\n=== {titles[pat]} ===")
        if not hits:
            print("  (no sites flagged)")
            continue
        hits.sort(key=lambda h: (-len(mods_by_fn[h[1]]), h[1], h[0]))
        for mod, fn, _pat, d in hits:
            impact = len(mods_by_fn[fn])
            if pat == 1:
                site = ("Ln " + ",".join(str(x) for x in d["lines"])) if d["lines"] else "(addr-only)"
                print(f"  [{impact}mod] {mod:26} {fn:38} ours={d['ours']} image={d['image']}  "
                      f"{d['which']}  {site}")
            elif pat == 2:
                print(f"  [{impact}mod] {mod:26} {fn:38} image={d['image_cond']} ours={d['ours_cond']}")
                for x in d["ti"]:
                    print(f"            T: {x}")
                for x in d["bi"]:
                    print(f"            B: {x}")
            else:
                # order[i] = which of our current params belongs at image position i
                reorder = " ".join(f"P{d['order'][i] + 1}->{i + 1}" for i in range(d["nparams"]))
                print(f"  [{impact}mod] {mod:26} {fn:38} {d['conv']:4} {d['lib']}  reorder: {reorder}")
                print(f"            image: {d['img']}")
                print(f"            ours : {d['our']}")
    print(f"\n# scanned {len(mods)} modules; "
          + ", ".join(f"{sum(1 for h in all_hits if h[2] == p)} Pattern-{p} hits" for p in sorted(patterns)))


if __name__ == "__main__":
    main()
