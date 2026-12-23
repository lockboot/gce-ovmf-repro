#!/usr/bin/env python3
"""fnlint MOD=<module> [FN=<name>]: for each target function paired to a built one (via fnbound),
report likely SOURCE-FORM differences, each with addresses as evidence. Heuristic; it points at where
to look, it does not prove the fix.

Checks, per paired function:
  - calling convention: ms_abi (EFIAPI) vs SysV, from prologue register use + shadow space (abi_guess).
  - status-test branch: je/jne vs js/jns after a test/cmp -- "!= EFI_SUCCESS" vs "EFI_ERROR(...)".
  - constant inlined vs loaded from a .rodata cell (FixedPcdGet immediate vs PcdGet cell / movabs vs rip).
  - return value: target sets eax/rax before ret while ours does not (or vice versa) -- VOID vs status.
  - helper inlined vs out-of-line: call-count and distinct-callee deltas.
  - call order / extra / missing call sites (callee-name sequence).
  - frame size (sub $N,%rsp) and callee-saved push-count deltas.

Mis-pairing guards (findings that trip one are tagged [LIKELY MIS-PAIRING] and ranked last):
  - contradicted by an IDENTICAL/REBASED module: if the built (object, symbol) is byte-exact in any
    module `compare` reports IDENTICAL/REBASED, the source is correct and the DIFF-module finding is
    almost certainly fnbound pairing the wrong function (needs out/<snap>/compare.txt).
  - frame delta > 0x40 between target and built: two functions that differ that much in stack frame
    are very unlikely to be the same function.
  - call-count over a mis-bounded range: if fnbound over-split a function (same symbol in >1 row)
    and the target calls sum to the built count, or the target range exceeds the built size by
    >0x50 (fnbound merged the next function in), the call-count delta is a boundary artifact.
  - byte-exact in this module: if funcmatch reports the built function EXACT against the image here,
    the source is already right, so any finding on it is a fnbound mis-pairing. Catches the case the
    IDENTICAL-module guard misses -- a function byte-exact inside a DIFF module (all of Shell etc.).

Reuses fnbound.collect() (which reuses gapaudit). Usage: python3 -I tools/fnlint.py <Module> [FN=Name]
"""
import importlib.util
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    s = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


ga = _load("gapaudit")
fb = _load("fnbound")

CALLEE_SAVED = ("rbx", "rbp", "r12", "r13", "r14", "r15", "rdi", "rsi")


def prologue_saves(body):
    regs = []
    for a, mn, ins in body:
        m = re.match(r"pushq?\s+%(\w+)", ins)
        if m and m[1] in CALLEE_SAVED:
            regs.append(m[1])
        elif mn.startswith(("sub", "mov", "lea", "push")):
            if mn.startswith("push") and not m:
                break
            if mn.startswith("sub"):
                break
        else:
            break
    return regs


def frame(body):
    for a, mn, ins in body[:12]:
        m = re.match(r"subq?\s+\$0x([0-9a-f]+),\s*%rsp", ins)
        if m:
            return int(m[1], 16)
    return 0


def status_branches(body):
    """sequence of (cc, addr) for a conditional branch that follows a test/cmp -- the EFI_ERROR vs
    != EFI_SUCCESS tell: js/jns test the sign bit (RETURN_STATUS high bit = EFI_ERROR); je/jne test
    equality to zero (== EFI_SUCCESS)."""
    out, armed = [], False
    for a, mn, ins in body:
        if mn.startswith(("test", "cmp")):
            armed = True
            continue
        m = re.match(r"(je|jne|js|jns|jg|jge|jl|jle|ja|jae|jb|jbe)\b", ins)
        if m and armed:
            out.append((m[1], a))
        armed = False
    return out


def callee_names(body, lo, hi, addr2name):
    seq = []
    for a, mn, ins in body:
        if mn.startswith(("call", "jmp")):
            t = fb.call_target(ins)
            if t is not None and lo <= t < hi:
                seq.append(addr2name.get(t, f"{t:#x}"))
    return seq


def sets_return(body):
    """True if the function writes eax/rax (other than xor-zeroing to 0) on a path to ret -- i.e. it
    returns a value. Cheap: any non-zeroing write to %eax/%rax, or a movabs to rax (a status)."""
    for a, mn, ins in body:
        if re.search(r",\s*%(eax|rax)$", ins) and not re.match(r"(xor|sub)\w*\s+%(eax|rax),\s*%(eax|rax)", ins):
            return True
        if re.match(r"movabsq?\s+\$0x[0-9a-f]+,\s*%rax", ins):
            return True
    return False


def const_forms(body):
    inline = sum(1 for _, _, ins in body if re.search(r"(movabsq?\s+\$0x|,\s*\$0x[0-9a-f]{5,})", ins))
    cells = sum(1 for _, mn, ins in body if mn.startswith("mov") and re.search(r"-?0x[0-9a-f]+\(%rip\),\s*%", ins))
    return inline, cells


_IDENT_CACHE = None


def identical_index(snap):
    """{(lib, symbol): module} for every function in a module that `compare` reports IDENTICAL or
    REBASED. Such a function is byte-exact against the image, so an identical (object, symbol) flagged
    in a DIFF module is almost certainly a mis-pairing, not a real source diff. Needs
    out/<snap>/compare.txt (written by `make compare|progress|metrics`); returns {} if absent, which
    disables the cross-check rather than failing."""
    global _IDENT_CACHE
    if _IDENT_CACHE is not None:
        return _IDENT_CACHE
    idx = {}
    snap = snap or ga.SNAP
    cmp_path = os.path.join(ga.ROOT, "out", snap, "compare.txt")
    if not os.path.exists(cmp_path):
        _IDENT_CACHE = idx
        return idx
    lines = [m for m in (re.match(r"(\S+)\s+(IDENTICAL|REBASED)\b", ln) for ln in open(cmp_path)) if m]
    # Resolve any @GUID prefixes to full GUIDs (as fnbound does); target_modules scans the FD, so
    # only do it when an IDENTICAL/REBASED module is a GUID copy (e.g. CpuDxe@6490F1C5).
    tmods = None
    for m in lines:
        base, _, gp = m.group(1).partition("@")
        guid = None
        if gp:
            if tmods is None:
                tmods = ga.target_modules(os.path.join(ga.ROOT, ga.FD))
            cands = [g for n, g, _pe in tmods if n == base and g.startswith(gp.upper())]
            if not cands:
                continue
            guid = cands[0]
        try:
            _efi, mapf = ga.built_paths(base, guid, snap)
            if not mapf or not os.path.exists(mapf):
                continue
            units, _ = ga.map_units(mapf)
        except Exception:
            continue
        for _addr, _size, fn, lib, _asm in units:
            idx.setdefault((lib, fn), m.group(1))
    _IDENT_CACHE = idx
    return idx


def exact_functions(mod, snap):
    """Set of built functions funcmatch.py reports EXACT (byte-identical to the image) for this
    module. fnbound already left the disassembly in out/gapaudit/<label>.{tgt,built}.s; run funcmatch
    on it + the module .map. A function exact here but flagged by fnlint is a mis-pairing (fnbound
    paired the wrong function) -- this is the one case the module-level IDENTICAL guard misses (a
    function byte-exact inside a DIFF module, e.g. all of Shell / ConPlatformDxe). {} if unavailable."""
    snap = snap or ga.SNAP
    label = mod.replace("@", "_")
    work = os.path.join(ga.ROOT, ga.WORK)
    tgt_s, built_s = os.path.join(work, label + ".tgt.s"), os.path.join(work, label + ".built.s")
    if not (os.path.exists(tgt_s) and os.path.exists(built_s)):
        return set()
    name0, _, gp = mod.partition("@")
    guid = None
    if gp:
        cands = [g for n, g, _pe in ga.target_modules(os.path.join(ga.ROOT, ga.FD))
                 if n == name0 and g.startswith(gp.upper())]
        if not cands:
            return set()
        guid = cands[0]
    _efi, mapf = ga.built_paths(name0, guid, snap)
    if not mapf or not os.path.exists(mapf):
        return set()
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "funcmatch.py"), tgt_s, built_s, mapf],
                           capture_output=True, text=True, timeout=120)
    except Exception:
        return set()
    return {m.group(1) for m in re.finditer(r"^EXACT\s+(\S+)", r.stdout, re.M)}


def main():
    args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
    pos = [a for a in sys.argv[1:] if "=" not in a]
    mod = args.get("MOD") or (pos[0] if pos else None)
    only = args.get("FN")
    if not mod:
        sys.exit(__doc__)
    d = fb.collect(mod, args.get("SNAP"), args.get("FD"))
    tins, lo, hi = d["tins"], d["tlo"], d["thi"]
    blo, bhi = d["blo"], d["bhi"]
    # addr -> name maps for callee-sequence comparison
    t_addr2name = {s: (paired or nm or f"{s:#x}") for s, e, nm, paired, conf, ev, idc in d["rows"]}
    b_addr2name = {v[0]: k for k, v in d["bfuncs"].items()}

    ident = identical_index(args.get("SNAP"))
    exact = exact_functions(mod, args.get("SNAP"))
    print(f"# fnlint {mod}  (paired target functions; source-form hints)")
    if not ident:
        print("# (IDENTICAL-module cross-check disabled: no out/<snap>/compare.txt; run make compare)")
    findings = []  # (s, paired, e, conf, hints, notes, contra, fdelta, tsize, bsz, has_cc, bcall)
    name_tcall = {}   # paired -> summed target call count over all its rows (for split detection)
    name_rows = {}    # paired -> number of rows (fnbound over-split -> >1)
    for s, e, nm, paired, conf, ev, idc in d["rows"]:
        if not paired or conf < 0.5:
            continue
        if only and paired != only and nm != only:
            continue
        tbody = [x for x in tins if s <= x[0] < e and x[1] not in ("int3", "nop") and not x[1].startswith("nop")]
        ba, bsz, lib, bev, bbody = d["bfuncs"][paired]
        if not tbody or not bbody:
            continue
        hints = []
        # calling convention
        ta = ga.abi_guess([x[2] for x in tbody[:ga.ABI_WINDOW]])
        bb = ga.abi_guess([x[2] for x in bbody[:ga.ABI_WINDOW]])
        if ta and bb and ta != bb:
            hints.append(f"calling-convention: target {ta} / built {bb} "
                         f"(saves t={prologue_saves(tbody)} b={prologue_saves(bbody)}, "
                         f"frame t={frame(tbody):#x} b={frame(bbody):#x}) @t:{tbody[0][0]:#x}")
        # frame / saves (even if abi agrees)
        elif frame(tbody) != frame(bbody) or prologue_saves(tbody) != prologue_saves(bbody):
            hints.append(f"frame/saves differ: target frame {frame(tbody):#x} saves {prologue_saves(tbody)} "
                         f"/ built frame {frame(bbody):#x} saves {prologue_saves(bbody)} @t:{tbody[0][0]:#x}")
        # status-test branch form
        tsb = [c for c, _ in status_branches(tbody)]
        bsb = [c for c, _ in status_branches(bbody)]
        tset, bset = set(tsb), set(bsb)
        if ({"js", "jns"} & tset) != ({"js", "jns"} & bset) or ({"je", "jne"} & tset) != ({"je", "jne"} & bset):
            ev_a = next((a for c, a in status_branches(tbody) if c in ("js", "jns", "je", "jne")), None)
            hints.append(f"status-test branch differs: target {tsb[:6]} / built {bsb[:6]} "
                         f"(js/jns = EFI_ERROR sign test; je/jne = == EFI_SUCCESS)"
                         + (f" @t:{ev_a:#x}" if ev_a else ""))
        # return value present vs VOID
        if sets_return(tbody) != sets_return(bbody):
            hints.append(f"return value: target {'sets' if sets_return(tbody) else 'no'} rax / "
                         f"built {'sets' if sets_return(bbody) else 'no'} rax (VOID vs status?)")
        # const inline vs cell
        ti, tc = const_forms(tbody)
        bi, bc = const_forms(bbody)
        if (tc > 0) != (bc > 0) and abs(tc - bc) >= 2:
            hints.append(f"constant form: target rip-cell loads={tc} inline={ti} / built cell={bc} inline={bi} "
                         f"(FixedPcdGet/PcdGet cell vs immediate)")
        # call-site count (names aren't compared: target library callees often lack a __func__ to
        # resolve, so a name-sequence diff would be pure noise; the count is robust).
        tseq = callee_names(tbody, lo, hi, t_addr2name)
        bseq = callee_names(bbody, blo, bhi, b_addr2name)
        name_tcall[paired] = name_tcall.get(paired, 0) + len(tseq)
        name_rows[paired] = name_rows.get(paired, 0) + 1
        has_cc = len(tseq) != len(bseq)
        if has_cc:
            hints.append(f"call sites: target {len(tseq)} / built {len(bseq)} "
                         f"(helper inlined vs out-of-line, or extra/missing call)")
        if not hints:
            continue
        contra = ident.get((lib, paired))
        fdelta = abs(frame(tbody) - frame(bbody))
        findings.append((s, paired, e, conf, hints, [], contra, fdelta, e - s, bsz, has_cc, len(bseq)))

    # Mis-pairing guards (post-pass so split sums are known): rank down findings that are probably
    # comparing two unrelated functions, or counting calls over a mis-bounded range.
    ranked = []
    for s, paired, e, conf, hints, notes, contra, fdelta, tsize, bsz, has_cc, bcall in findings:
        demote = 0
        if paired in exact:
            notes.append(f"{paired} is byte-exact vs the image (funcmatch) in THIS module, so this "
                         f"finding is a fnbound mis-pairing, not a source diff")
            demote = 2
        if contra:
            notes.append(f"contradicted by IDENTICAL module {contra} (same object+symbol is byte-exact "
                         f"there, so this is almost certainly a mis-pairing, not a source diff)")
            demote = 2
        if fdelta > 0x40:
            notes.append(f"probable mis-pairing (frame delta {fdelta:#x} > 0x40)")
            demote = max(demote, 1)
        if has_cc:
            if name_rows[paired] > 1 and name_tcall[paired] == bcall:
                notes.append(f"call-count unreliable: fnbound over-split {paired} into {name_rows[paired]} "
                             f"rows whose target calls sum to {name_tcall[paired]} = built {bcall}")
                demote = max(demote, 1)
            elif tsize - bsz > 0x50:
                notes.append(f"call-count unreliable: target range {tsize:#x} exceeds built {bsz:#x} by "
                             f">0x50 (fnbound likely merged the next function into this range)")
                demote = max(demote, 1)
        ranked.append((demote, s, paired, e, conf, hints, notes))

    for demote, s, paired, e, conf, hints, notes in sorted(ranked, key=lambda f: (f[0], f[1])):
        tag = "  [LIKELY MIS-PAIRING]" if demote else ""
        print(f"  {paired}  t:{s:#x}-{e:#x}  conf {conf:.2f}{tag}")
        for h in hints:
            print(f"      - {h}")
        for n in notes:
            print(f"      ! {n}")


if __name__ == "__main__":
    main()
