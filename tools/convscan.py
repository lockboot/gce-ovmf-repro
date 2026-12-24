#!/usr/bin/env python3
"""convscan.py <Module> [<Module> ...]: infer each callee's calling convention from how the IMAGE's
call sites treat it, and flag callees whose image convention DISAGREES with our build's.

The lever (G138/G141/G144): in this firmware EFIAPI == MS x64 ABI (rcx,rdx,r8,r9 args; rbx,rbp,
rdi,rsi,r12-r15 callee-saved) and a non-EFIAPI function == SysV (rdi,rsi,rdx,rcx,r8,r9 args;
rbx,rbp,r12-r15 callee-saved -- rdi/rsi are VOLATILE). A caller reveals what it believes about a
callee:
  * an argument loaded into %rdi or %rsi just before the call  => callee is SysV (ms_abi never
    passes args in rdi/rsi);
  * args only in %rcx/%rdx/%r8/%r9 (no rdi/rsi arg)             => callee is MS ABI;
  * rdi/rsi SAVED to a callee-saved reg / pushed around the call (value needed after) => the callee
    clobbers them => SysV (the VOID-callee tell, e.g. CreateVirtualEvent in G144);
  * a 0x20+ shadow-space reservation in the caller's prologue   => it calls at least one MS ABI callee.

We run the inference on BOTH the image module and our build, aggregate per callee by name (image
names from fnbound MOD= evidence-based ranges; our names from the .map), and report any callee where
the image's assumed convention != ours. Each disagreement is a lead: flip the callee's EFIAPI in our
source (keeping it byte-exact) to match the image, as G138/G141/G144 did.

Usage:
  tools/convscan.py SecurityStubDxe BdsDxe PvUefiRuntimeDxe ...
  tools/convscan.py --all-parked          # the lane1 parked-function set
Outputs a per-callee table and a DISAGREEMENTS section. Heuristic, not proof: verify a flagged
callee by disassembly + a build before acting (the callee must stay byte-exact)."""
import os, re, sys, subprocess, collections

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.dirname(HERE)
IMAGE = "goog-edk2:build"
OUT = None  # resolved from the Makefile

PARKED = ["CoreLoadPeImage", "SetMemorySharedOrPrivate", "IsCertHashFoundInDbx",
          "Tcg2MeasurePeImage", "Tcg2MeasureGptTable", "GetBootInfo", "GetFileInfo",
          "ReadFileToNewBuffer", "FindBootCsvWithinDirectory", "ProcessCsv",
          "SecMapApicBaseUnencrypted", "InstallQemuFwCfgTables", "ApplyPcdWindowOverrides",
          "ShouldProcessHashExtendEvent"]

RAWLINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")
ARGREGS_MS = ("rcx", "rdx", "r8", "r9")
ARGREGS_SYSV = ("rdi", "rsi", "rdx", "rcx", "r8", "r9")
# registers that distinguish the two ABIs when they appear as an *argument*
SYSV_ONLY_ARG = ("rdi", "rsi")   # ms_abi never passes args here; they are callee-saved under ms_abi


def sh(cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def makevar(name):
    out = sh(["make", "-C", WORK, "-s", f"--eval=__pv:;@echo $({name})", "__pv"]).strip()
    return out


def raw_insns(path):
    out = []
    for line in open(path):
        m = RAWLINE.match(line)
        if not m:
            continue
        full = m[2].strip()
        bare = re.sub(r"\s+#.*$", "", full).strip()
        bare = re.sub(r"\s+<[^>]*>\s*$", "", bare).strip()   # drop '<.text+0xNNN>' call/branch annotation
        mn = bare.split()[0] if bare else ""
        out.append((int(m[1], 16), mn, bare, full))
    return out


def call_target(bare):
    m = re.match(r"callq?\s+0x([0-9a-f]+)$", bare)
    return int(m[1], 16) if m else None


def is_indirect_call(bare):
    return bool(re.match(r"callq?\s+\*", bare))


WRITE_RE = re.compile(r"[,\t ]%(r[a-z0-9]+)$")       # dest reg of a mov/lea/xor/... (AT&T: last operand)
ANYREG = re.compile(r"%(rdi|rsi|rcx|rdx|r8|r9|rbx|rbp|r12|r13|r14|r15|rax)\b")


def dest_reg(bare):
    """destination (last operand) register of a reg-writing instruction, or None."""
    m = re.search(r",\s*%([a-z0-9]+)$", bare)
    if m:
        return m[1]
    # single-operand writers: push/pop don't set arg regs; inc/dec/not/neg/sete/setne write op0
    m = re.match(r"(?:sete|setne|setb|seta|setg|setl|sets)\s+%([a-z0-9]+)$", bare)
    return m[1] if m else None


def classify_callsite(insns, idx):
    """Infer the callee convention of the call at insns[idx]. Returns ('sysv'|'msabi'|'?', reason).
    Scan backwards over the argument-setup window (until the previous call/ret/label-ish boundary)."""
    # collect the register writes in the setup window (back to the previous call or ~14 insns)
    writes = []            # (reg, bare) most-recent-first
    pushes_rdi = pushes_rsi = False
    j = idx - 1
    steps = 0
    while j >= 0 and steps < 16:
        addr, mn, bare, full = insns[j]
        if mn.startswith("call") or mn in ("retq", "ret", "jmp", "jmpq"):
            break
        if mn in ("pushq", "push"):
            if re.search(r"%rdi$", bare):
                pushes_rdi = True
            if re.search(r"%rsi$", bare):
                pushes_rsi = True
        d = dest_reg(bare)
        if d:
            writes.append((d, bare))
        j -= 1
        steps += 1
    wregs = [d for d, _ in writes]
    # an argument loaded into rdi/rsi => SysV (ms_abi never args there)
    if "rdi" in wregs or "rsi" in wregs:
        # make sure it looks like an arg load (mov/lea/xor into rdi/rsi), not a spill target
        for d, bare in writes:
            if d in SYSV_ONLY_ARG and re.match(r"(mov|lea|xor|and|or|add|sub|pop|movzx|movzbl|movabsq)", bare):
                return "sysv", f"arg in %{d}"
    # rcx as arg0 with no rdi/rsi arg => ms_abi
    if "rcx" in wregs:
        return "msabi", "arg in %rcx (no rdi/rsi arg)"
    if pushes_rdi and pushes_rsi:
        return "sysv", "rdi+rsi saved around call"
    return "?", "no arg-reg evidence (VOID callee? check rdi/rsi liveness)"


def func_ranges_image(mod):
    """image addr -> name, from fnbound MOD= evidence-based ranges."""
    out = {}
    txt = sh([sys.executable, "-I", os.path.join(HERE, "fnbound.py"), f"MOD={mod}"])
    for line in txt.splitlines():
        m = re.search(r"t:0x([0-9a-f]+)-0x([0-9a-f]+)\s+(\S+)\s+conf\s+([0-9.]+)", line)
        if m:
            s, e, nm, conf = int(m[1], 16), int(m[2], 16), m[3], float(m[4])
            if nm and nm != "?" and float(conf) >= 0.3:
                out[s] = (nm, s, e)
    return out


def func_ranges_map(mapfile):
    """our addr -> name, from the .map (symbol table lines)."""
    out = {}
    if not os.path.exists(mapfile):
        return out
    for line in open(mapfile, errors="ignore"):
        # map lines: "   <addr>   <addr>   <size>  <n>   path(obj):(.text.NAME)"  then a bare NAME line
        m = re.match(r"\s*([0-9a-f]{2,})\s+[0-9a-f]+\s+[0-9a-f]+\s+\d+\s+.*:\(\.text\.(\w+)\)", line)
        if m:
            out[int(m[1], 16)] = m[2]
    return out


def resolve(addr, ranges):
    """name for a call target addr. A call always targets a function START, so match the start
    EXACTLY -- never an enclosing range (that mis-attributes calls to unnamed neighbours, e.g. a
    tiny intrinsic whose fnbound range swallows the real callee)."""
    v = ranges.get(addr)
    if v is None:
        return None
    return v[0] if isinstance(v, tuple) else v


def scan(sfile, ranges, by_map=False):
    """aggregate callee -> Counter(convention votes) over all call sites in sfile."""
    insns = raw_insns(sfile)
    votes = collections.defaultdict(collections.Counter)
    for i, (addr, mn, bare, full) in enumerate(insns):
        if not mn.startswith("call"):
            continue
        if is_indirect_call(bare):
            continue
        tgt = call_target(bare)
        if tgt is None:
            continue
        name = resolve(tgt, ranges)
        if not name:
            continue
        conv, _ = classify_callsite(insns, i)
        if conv != "?":
            votes[name][conv] += 1
        else:
            votes[name]["?"] += 1
    return votes


def majority(counter):
    sysv, ms = counter.get("sysv", 0), counter.get("msabi", 0)
    if sysv and not ms:
        return "sysv"
    if ms and not sysv:
        return "msabi"
    if sysv > ms:
        return "sysv?"
    if ms > sysv:
        return "msabi?"
    return "?"


def disasm(outdir, mod):
    tgt = os.path.join(outdir, "diff", "tgt", f"{mod}.efi")
    our = os.path.join(outdir, f"{mod}.efi")
    if not (os.path.exists(tgt) and os.path.exists(our)):
        subprocess.run(["make", "-C", WORK, "-s", "fnmatch", f"MOD={mod}"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    work = os.path.join(outdir, "convscan")
    os.makedirs(work, exist_ok=True)
    ts, os_ = os.path.join(work, f"{mod}.tgt.s"), os.path.join(work, f"{mod}.our.s")
    rel_t = os.path.relpath(tgt, outdir)
    rel_o = os.path.relpath(our, outdir)
    script = (f"llvm-objdump -d --no-show-raw-insn '/o/{rel_t}' > '/o/convscan/{mod}.tgt.s' && "
              f"llvm-objdump -d --no-show-raw-insn '/o/{rel_o}' > '/o/convscan/{mod}.our.s'")
    subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}",
                    "-v", f"{os.path.abspath(outdir)}:/o", IMAGE, "bash", "-c", script],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return ts, os_


def main():
    global OUT
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    if args == ["--all-parked"]:
        # map parked function names to their modules is nontrivial; the user passes modules.
        print("pass module names; the parked functions live in: SecurityStubDxe (crypt/Tcg2/Dbx),\n"
              "BdsDxe (CSV/fallback), PvUefiRuntimeDxe, PlatformPei (SecMapApicBaseUnencrypted),\n"
              "QemuFwCfgAcpiPlatform (InstallQemuFwCfgTables/ApplyPcdWindowOverrides), DxeCore (CoreLoadPeImage)")
        return
    OUT = makevar("OUT")
    outdir = os.path.join(WORK, OUT)
    for mod in args:
        print(f"\n===== {mod} =====")
        ts, os_ = disasm(outdir, mod)
        if not (os.path.exists(ts) and os.path.exists(os_)):
            print(f"  (could not disassemble {mod}; build it first)")
            continue
        img_ranges = func_ranges_image(mod)
        our_ranges = func_ranges_map(os.path.join(outdir, f"{mod}.map"))
        img_votes = scan(ts, img_ranges)
        our_votes = scan(os_, our_ranges)
        names = sorted(set(img_votes) | set(our_votes))
        print(f"  {'callee':<40} {'image':<10} {'ours':<10} note")
        strong, weak = [], []
        for nm in names:
            iv, ov = majority(img_votes.get(nm, collections.Counter())), majority(our_votes.get(nm, collections.Counter()))
            note = ""
            ib, obb = iv.rstrip("?"), ov.rstrip("?")
            if ib and obb and ib != obb:
                if not (iv.endswith("?") or ov.endswith("?")):
                    note = "<<< DISAGREE (lead)"
                    strong.append((nm, iv, ov))
                else:
                    note = "<< disagree? (low-confidence, verify)"
                    weak.append((nm, iv, ov))
            print(f"  {nm:<40} {iv:<10} {ov:<10} {note}")
        if strong:
            print(f"  -- {len(strong)} STRONG lead(s): " + ", ".join(f"{n}(img {i}/ours {o})" for n, i, o in strong))
        else:
            print("  -- no strong convention leads")
        if weak:
            print(f"  -- {len(weak)} weak/low-confidence (verify by hand, often heuristic noise): "
                  + ", ".join(n for n, i, o in weak))


if __name__ == "__main__":
    main()
