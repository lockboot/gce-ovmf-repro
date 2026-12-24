#!/usr/bin/env python3
"""calltargets.py: find hidden call-target differences that funcmatch's masking hides.

funcmatch/funcorder normalise call/jmp targets to a placeholder, so a function counted
"exact" can call a DIFFERENT callee in the image than in our build. This walks every
EXACT-matched function in each DIFF module, pairs its instructions image-vs-ours (they are
masked-equal, so same sequence), and for each inter-function call/tail-jmp compares the
CALLEE BY BODY (masked), not by name.

Why body, not name: duplicate-body functions (e.g. two byte-identical cached TdIsEnabled
wrappers with different static caches) make funcorder's name pairing ambiguous/arbitrary, so
a name compare false-flags. Masked body equality is the true identity: if the image's callee
and our callee have equal masked bodies they ARE the same function (placement/alias, not a
behaviour difference); if they differ it is a real wrong-callee.

usage:  python3 -I calltargets.py [Module ...]    (default: all DIFF modules)
Run from the repo root (work/build) after `make build`. Generates `make fnmatch MOD=X`
artifacts if missing.
"""
import subprocess, re, os, sys

D = None  # out/<snap>/ dir, resolved below
BR = "edk2/Build/OvmfX64/DEBUG_CLANGDWARF"

CF = re.compile(r"^(call|callq|jmp|jmpq|j[a-z]+)\b")
LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")
TGTADDR = re.compile(r"\b0x([0-9a-f]+)\b")

def sh(c):
    return subprocess.run(c, shell=True, capture_output=True, text=True).stdout

def snapdir():
    for d in sorted(os.listdir("out")):
        if os.path.isdir(f"out/{d}") and os.path.isdir(f"out/{d}/diff"):
            return f"out/{d}"
    sys.exit("no out/<snap>/diff found; run make fnmatch first")

def norm(ins):
    s = re.sub(r"#.*", "", ins)
    s = re.sub(r"<[^>]*>", "", s).strip()   # strip <.text+0xNN> / <sym> target comments
    s = re.sub(r"0x[0-9a-f]+\(%rip\)", "RIP", s)
    s = re.sub(r"(call|callq|jmp|jmpq|j[a-z]+)\s+(?:0x)?[0-9a-f]+", r"\1 T", s)
    s = re.sub(r"\b0x[0-9a-f]{4,}\b", "IMM", s)
    return re.sub(r"\s+", " ", s)

def parse(path):
    """-> list of (addr, raw_insn), sorted by addr."""
    rows = []
    for l in open(path):
        m = LINE.match(l)
        if m:
            rows.append((int(m.group(1), 16), m.group(2).strip()))
    rows.sort()
    return rows

def body_norm(rows, lo, hi):
    return [norm(t) for a, t in rows if lo <= a < hi]

def ctl_target(ins):
    """for a control-flow insn return (mnemonic, target_addr or None)."""
    m = CF.match(ins)
    if not m:
        return None
    mn = m.group(1)
    # direct target is the first 0x.... operand (objdump prints it before the <..> comment)
    rest = ins[m.end():]
    rest = re.sub(r"<.*", "", rest)  # drop symbol comment
    tm = TGTADDR.search(rest)
    return (mn, int(tm.group(1), 16) if tm else None)

def load_map(path):
    """our .text functions: list of (addr, size, name), plus addr->(name,size)."""
    fns = []
    pat = re.compile(r"^\s*([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+.*\(\.text\.([A-Za-z_][\w]*)\)\s*$")
    for l in open(path):
        m = pat.match(l)
        if m:
            fns.append((int(m.group(1), 16), int(m.group(2), 16), m.group(3)))
    fns.sort()
    return fns

def funcorder_exact(mod):
    out = sh(f"python3 -I tools/funcorder.py {D}/diff/{mod}.tgt.s {D}/diff/{mod}.built.s {D}/{mod}.map")
    exact = []
    for l in out.splitlines():
        m = re.match(r"t:\s*0x([0-9a-f]+)\s+b:0x([0-9a-f]+)\s+(\S+)", l)
        if m:
            exact.append((int(m.group(1), 16), int(m.group(2), 16), m.group(3)))
    return exact

def fn_at(fns, addr):
    """our function containing addr -> (start,size,name) or None."""
    lo, hi = 0, len(fns)
    best = None
    for s, sz, n in fns:
        if s <= addr < s + sz:
            return (s, sz, n)
        if s == addr:
            return (s, sz, n)
    return None

def analyse(mod):
    import bisect, collections
    tgt, built, mp = f"{D}/diff/{mod}.tgt.s", f"{D}/diff/{mod}.built.s", f"{D}/{mod}.map"
    if not (os.path.exists(tgt) and os.path.exists(built) and os.path.exists(mp)):
        sh(f"make -s fnmatch MOD={mod}")
    if not os.path.exists(tgt):
        return [f"{mod}: no artifacts"]
    irows = parse(tgt); orows = parse(built)
    fns = load_map(mp)
    name2fn = {n: (s, sz) for s, sz, n in fns}
    b2name = {s: n for s, sz, n in fns}
    exact = funcorder_exact(mod)
    img_start2name = {t: n for t, b, n in exact}
    exact_names = {n for t, b, n in exact}
    ooa = [a for a, _ in orows]; ioa = [a for a, _ in irows]
    oidx = {a: t for a, t in orows}; iidx = {a: t for a, t in irows}

    def win(rows_addr, rows_idx, start, n):
        """masked bodies of n instructions from start (by addr list)."""
        i = bisect.bisect_left(rows_addr, start)
        return [norm(rows_idx[a]) for a in rows_addr[i:i + n]]

    def obody_range(start, size):
        i = bisect.bisect_left(ooa, start); j = bisect.bisect_left(ooa, start + size)
        return [norm(oidx[a]) for a in ooa[i:j]]

    # masked-body signature counts over ALL our functions (for uniqueness confidence)
    sig_count = collections.Counter()
    name_sig = {}
    for s, sz, n in fns:
        sig = tuple(obody_range(s, sz)); name_sig[n] = sig; sig_count[sig] += 1
    # image fn start -> body-matched our name (unique matches only), for naming image callees
    def name_image(itg, ninstr):
        if itg in img_start2name:
            return img_start2name[itg]
        body = tuple(win(ioa, iidx, itg, ninstr))
        if sig_count.get(body, 0) == 1:
            for n2, sg in name_sig.items():
                if sg == body:
                    return n2 + "(elsewhere)"
        return f"img0x{itg:x}"

    findings = []
    for t_addr, b_addr, name in exact:
        sz = name2fn.get(name, (None, None))[1]
        if not sz:
            continue
        iseg = irows[bisect.bisect_left(ioa, t_addr):bisect.bisect_left(ioa, t_addr + sz)]
        oseg = orows[bisect.bisect_left(ooa, b_addr):bisect.bisect_left(ooa, b_addr + sz)]
        if len(iseg) != len(oseg):
            continue
        caller_unique = sig_count.get(name_sig.get(name), 9) == 1
        for (ia, iins), (oa, oins) in zip(iseg, oseg):
            ict, oct = ctl_target(iins), ctl_target(oins)
            if not ict or not oct:
                continue
            itg, otg = ict[1], oct[1]
            if itg is None or otg is None:
                continue
            if (b_addr <= otg < b_addr + sz) and (t_addr <= itg < t_addr + sz):
                continue  # local branch both sides
            our_name = b2name.get(otg)
            if our_name is None:
                continue
            ocstart, ocsize = name2fn[our_name]
            obody = obody_range(ocstart, ocsize)
            ibody = win(ioa, iidx, itg, len(obody))
            if obody == ibody:
                continue  # image callee byte-equal to ours -> same function (alias/placement ok)
            img_label = name_image(itg, len(obody))
            # confidence: HIGH when caller is uniquely paired and our callee is non-trivial & unique
            our_unique = sig_count.get(name_sig.get(our_name), 9) == 1
            # caller mis-pairing (duplicate-body caller) is the main false-positive source;
            # a unique caller + unique our-callee is a reliable wrong-callee signal.
            conf = "HIGH" if (caller_unique and our_unique) else "low"
            # our callee EXACT => image should call its byte-twin; calling something else is a
            # true wrong-callee. our callee NON-exact => the callee is itself a DIFF function, so
            # an unpaired image target is the expected divergence, not a wrong-callee.
            tag = "wrong-callee" if our_name in exact_names else "callee-is-DIFF"
            findings.append((name, oa - b_addr, our_name, img_label, conf, tag))
    return findings

def main():
    global D
    D = snapdir()
    mods = sys.argv[1:]
    if not mods:
        for l in sh("make -s compare").splitlines():
            p = l.split()
            if len(p) >= 2 and p[1] == "DIFF":
                mods.append(p[0])
    print(f"# snap {D}; modules: {' '.join(mods)}")
    total = 0
    for mod in mods:
        res = analyse(mod)
        if res and isinstance(res[0], str):
            print(res[0]); continue
        if not res:
            print(f"{mod}: no call-target mismatches in exact functions")
            continue
        res.sort(key=lambda r: (r[4] != "HIGH", r[5] != "wrong-callee", r[0]))
        hi = sum(1 for r in res if r[4] == "HIGH" and r[5] == "wrong-callee")
        print(f"\n== {mod}: {len(res)} site(s), {hi} HIGH wrong-callee ==")
        for caller, off, ours, img, cls, tag in res:
            print(f"  [{cls:4} {tag:14}] {caller}+0x{off:x}: ours={ours}  image={img}")
            total += 1
    print(f"\n# total mismatch sites: {total}")

if __name__ == "__main__":
    main()
