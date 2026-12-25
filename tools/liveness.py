#!/usr/bin/env python3
"""liveness.py MOD FN -- per-call-site liveness diff of our build vs the target.

Several hard functions differ only in how many values the image keeps live across calls (how many
callee-saved registers / stack slots it preserves). This tool, for each call site in FN, computes
which callee-saved registers hold a value live ACROSS the call in the target vs in our build, and
flags values live in one build but not the other. For OUR side it maps each flagged register's
defining and last-use instruction to a source line via the CLANGDWARF .debug_line table, so the
output names the statement that keeps the extra value alive (or where the image's extra value is
used). Also reports the prologue callee-saved save-set (the definitive "N more/fewer values" signal)
and the frame size.

usage: python3 -I tools/liveness.py <Module> <Function> [--snap S]

Method: real CFG liveness (backward dataflow to fixpoint over the function's basic blocks, using
jump targets parsed from the disassembly), over the MS x64 / EFIAPI callee-saved set
{rbx,rbp,rsi,rdi,r12,r13,r14,r15}. Instruction read/write sets use an operand model (AT&T, last
operand = dest); calls do NOT kill callee-saved regs (callee preserves them), so a callee-saved reg
"live across" a call = it is live on the call's fall-through edge. Target call sites are aligned to
ours by order (with a callq-count sanity check). Pure Python over `make fnmatch` .s + host objdump
--dwarf; no Docker.
"""
import sys, os, re, subprocess, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from funcmatch import funcs

SNAP = "clang-llvmorg-24-init-211-g4584a648-1"
CALLEE = {"rbx", "rbp", "rsi", "rdi", "r12", "r13", "r14", "r15"}
SUB = {  # sub-register -> canonical 64-bit
    "ebx":"rbx","bx":"rbx","bl":"rbx", "ebp":"rbp","bp":"rbp","bpl":"rbp",
    "esi":"rsi","si":"rsi","sil":"rsi", "edi":"rdi","di":"rdi","dil":"rdi",
}
for n in (12,13,14,15):
    SUB[f"r{n}d"]=f"r{n}"; SUB[f"r{n}w"]=f"r{n}"; SUB[f"r{n}b"]=f"r{n}"
def canon(r):
    r=r.lstrip('%'); return SUB.get(r, r) if (SUB.get(r,r) in CALLEE or r in CALLEE) else None

REG = re.compile(r"%([a-z0-9]+)")
# mnemonics whose last operand is read+modified (not pure write)
RMW = {"add","sub","and","or","xor","adc","sbb","shl","shr","sar","rol","ror","inc","dec",
       "neg","not","imul","adcx","adox","xadd","bts","btr","btc","shld","shrd"}
NOWRITE = {"cmp","test","push","ucomisd","comisd","bt"}  # all operands read, no GP write

def split_ops(s):
    out=[]; depth=0; cur=""
    for c in s:
        if c=='(' : depth+=1
        if c==')' : depth-=1
        if c==',' and depth==0: out.append(cur.strip()); cur=""
        else: cur+=c
    if cur.strip(): out.append(cur.strip())
    return out

def rw(mnem, ops):
    """Return (reads:set, writes:set) of canonical callee-saved regs for one instruction."""
    reads=set(); writes=set()
    base=mnem.rstrip("bwlq").rstrip("0123456789") or mnem
    mn=re.sub(r"(b|w|l|q)$","",mnem)
    # strip size suffix smartly: compare against known stems
    stem=mnem
    for suf in ("q","l","w","b"):
        if mnem.endswith(suf) and mnem[:-1] in (RMW|NOWRITE|{"mov","lea","movabs","movzx","movsx","movzbl","movzwl","movslq","movsbl","pop","cmov"}):
            stem=mnem[:-1]; break
    stem=re.sub(r"^(movz|movs)[bwl][wlq]$","mov",stem)
    stem=re.sub(r"^set[a-z]+$","set",stem)
    stem=re.sub(r"^cmov[a-z]+$","cmov",stem)
    stem=re.sub(r"^j[a-z]+$","j",stem)
    def regs_in(op):
        if '(' in op:  # memory operand: base/index are reads
            return [canon(m) for m in REG.findall(op)]
        m=REG.findall(op)
        return [canon(m[0])] if m else []
    if not ops: return reads,writes
    if stem in ("j","call","ret","jmp","nop","leave","cqto","cdqe","int3","ud2","hlt"):
        # control/none: callee-saved not written; a call doesn't kill callee-saved
        for op in ops:
            for r in regs_in(op):
                if r: reads.add(r)
        return reads,writes
    dest=ops[-1]
    # xor/sub reg,reg (same) => zero-idiom write only
    if stem in ("xor","sub") and len(ops)==2 and ops[0]==ops[1] and '(' not in ops[0]:
        r=canon(ops[0])
        if r: writes.add(r)
        return reads,writes
    # sources (all but dest), plus any memory regs in dest
    for op in ops[:-1]:
        for r in regs_in(op):
            if r: reads.add(r)
    if '(' in dest:            # dest is memory: its regs are reads (address), no GP write
        for r in regs_in(dest):
            if r: reads.add(r)
    else:
        r=canon(dest)
        if r:
            if stem in NOWRITE or stem in ("cmp","test","push","bt","ucomisd","comisd"):
                reads.add(r)
            elif stem in RMW or stem=="cmov":
                reads.add(r); writes.add(r)
            else:               # mov/lea/pop/set/movzx/... : pure write
                writes.add(r)
    return reads,writes

def load(path, lo, hi):
    ins=[]
    for l in open(path):
        m=re.match(r"\s+([0-9a-f]+):\s+(\S+)\s*(.*)",l)
        if m:
            a=int(m[1],16)
            if lo is None or lo<=a<hi:
                ins.append((a, m[2], m[3].split("#")[0].strip()))
    return ins

def analyze(ins):
    """CFG backward liveness over callee-saved regs. Returns live_out per index + call indices."""
    n=len(ins); addr2i={a:i for i,(a,_,_) in enumerate(ins)}
    RW=[rw(mn,split_ops(op)) for _,mn,op in ins]
    succ=[[] for _ in range(n)]
    for i,(a,mn,op) in enumerate(ins):
        stem=re.sub(r"^j[a-z]+$","j",mn)
        tgt=None
        if stem in ("j","jmp") or re.match(r"^j",mn):
            m=re.match(r"0x([0-9a-f]+)",op)
            if m and int(m.group(1),16) in addr2i: tgt=addr2i[int(m.group(1),16)]
        if mn in ("jmp","jmpq") or re.match(r"^jmp",mn):
            if tgt is not None: succ[i]=[tgt]
            else: succ[i]=[]            # computed/tail jmp: no local succ
        elif mn in ("ret","retq","ud2","hlt"):
            succ[i]=[]
        elif re.match(r"^j",mn):        # conditional
            succ[i]=[i+1]+([tgt] if tgt is not None else [])
        else:
            succ[i]=[i+1] if i+1<n else []
    live_in=[set() for _ in range(n)]
    changed=True
    while changed:
        changed=False
        for i in range(n-1,-1,-1):
            lo=set()
            for s in succ[i]:
                if s<n: lo|=live_in[s]
            r,w=RW[i]
            ni=(lo-w)|r
            if ni!=live_in[i]: live_in[i]=ni; changed=True
    live_out=[set().union(*[live_in[s] for s in succ[i] if s<n]) if succ[i] else set() for i in range(n)]
    calls=[i for i,(_,mn,_) in enumerate(ins) if mn in ("call","callq") or mn.startswith("call")]
    return live_out, calls, RW

def prologue_saves(ins):
    saves=[]
    for a,mn,op in ins:
        if mn.startswith("push"):
            r=canon(op)
            if r: saves.append(r)
        elif mn.startswith("sub") and "rsp" in op:
            break
        elif not mn.startswith("push"):
            if saves: break
    return saves

def frame_size(ins):
    for a,mn,op in ins:
        if mn.startswith("sub") and "%rsp" in op:
            m=re.search(r"\$0x([0-9a-f]+)",op)
            if m: return int(m.group(1),16)
    return 0

def find_dll(mod):
    import glob
    for p in glob.glob(f"edk2/Build/*/*/X64/**/{mod}/DEBUG/{mod}.dll", recursive=True):
        return p
    return None

def dwarf_lines(mod, lo=None, hi=None):
    """addr(int, .text RVA) -> (file:line) via `objdump -dl` on the linked .dll (final RVAs).
    The .efi is debug-stripped and the per-COMDAT .debug_line is section-relative, but the .dll
    disassembled with -l interleaves file:line at final RVAs, so we parse that."""
    dll=find_dll(mod); out={}
    if not dll: return out
    cmd=["objdump","-dl",dll]
    if lo is not None: cmd[1:1]=[f"--start-address={lo}", f"--stop-address={hi}"]; cmd.remove("-dl"); cmd.insert(1,"-dl")
    try:
        r=subprocess.run(["objdump","-dl",f"--start-address={lo or 0}",f"--stop-address={hi or 0xffffffff}",dll],
                         capture_output=True,text=True,timeout=180)
        cur=None
        for l in r.stdout.splitlines():
            m=re.search(r"([\w./+-]+\.(?:c|h)):(\d+)\s*$",l)
            if m: cur=f"{os.path.basename(m.group(1))}:{m.group(2)}"; continue
            d=re.match(r"\s+([0-9a-f]+):\s",l)
            if d and cur: out[int(d.group(1),16)]=cur
    except Exception:
        pass
    return out

def main():
    global SNAP
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("mod"); ap.add_argument("fn"); ap.add_argument("--snap",default=SNAP)
    a=ap.parse_args()
    SNAP=a.snap
    D=f"out/{SNAP}/diff"
    mapf=f"out/{SNAP}/{a.mod}.map"
    lo=hi=None
    for name,addr,size in funcs(mapf):
        if name==a.fn: lo,hi=addr,addr+size; break
    if lo is None: sys.exit(f"{a.fn} not in {mapf}")
    b=load(f"{D}/{a.mod}.built.s",lo,hi)
    # target: align by matching the built body as a window (reuse rrdiff's approach, masked)
    from asmdiff import norm
    tn=norm(f"{D}/{a.mod}.tgt.s"); tins=[x for x,_ in tn]; tadr=[x for _,x in tn]
    bn=norm(f"{D}/{a.mod}.built.s"); bbody=[x for x,ad in bn if lo<=int(ad,16)<hi]
    import difflib
    cand={max(0,i) for anchor in bbody[:4] for i,x in enumerate(tins) if x==anchor}
    best=(0.0,0)
    for i in cand:
        r=difflib.SequenceMatcher(None,tins[i:i+len(bbody)],bbody,autojunk=False).ratio()
        if r>best[0]: best=(r,i)
    wi=best[1]
    t=load(f"{D}/{a.mod}.tgt.s", int(tadr[wi],16), int(tadr[min(wi+len(bbody),len(tadr)-1)],16)+1)
    # Bound the target window at the function end. The window length is taken from the built
    # body, but the target fn can be shorter (our build has extra insns), so the raw window
    # overruns into the next function and miscounts its first call. Truncate at the first
    # ret/hlt/ud2 immediately followed by a prologue (push %rXX / sub $imm,%rsp / endbr), which
    # is a function boundary. (ours)
    def _is_prologue(mn, op):
        return mn.startswith("push") or mn in ("endbr64", "endbr32") or (mn.startswith("sub") and "%rsp" in op)
    for j in range(len(t)-1):
        if t[j][1] in ("ret", "retq", "hlt", "ud2") and _is_prologue(t[j+1][1], t[j+1][2]):
            t=t[:j+1]; break
    bl,bc,_=analyze(b); tl,tc,_=analyze(t)
    print(f"# {a.mod}:{a.fn}  built {len(b)}i {len(bc)}calls frame 0x{frame_size(b):x} saves {prologue_saves(b)}")
    print(f"#            target {len(t)}i {len(tc)}calls frame 0x{frame_size(t):x} saves {prologue_saves(t)}")
    if len(bc) != len(tc):
        print(f"# WARN: built/target call counts differ ({len(bc)} vs {len(tc)}); target window may still "
              f"mis-bound (overrun into a neighbour, or a real extra call). Verify the fn end by hand.")
    dw=dwarf_lines(a.mod, lo, hi)
    print(f"# per-call live-across callee-saved (aligned by call order; * = differs):")
    for k in range(max(len(bc),len(tc))):
        bset=bl[bc[k]] if k<len(bc) else None
        tset=tl[tc[k]] if k<len(tc) else None
        if bset is None or tset is None:
            print(f"  call#{k:2d}: COUNT MISMATCH built={bset} target={tset}"); continue
        onlyb=bset-tset; onlyt=tset-bset
        mark="*" if (onlyb or onlyt) else " "
        ba=b[bc[k]][0]
        line=f" {mark}call#{k:2d} @0x{ba:x}  built={sorted(bset)} target={sorted(tset)}"
        if onlyb: line+=f"  OURS-EXTRA={sorted(onlyb)}"
        if onlyt: line+=f"  IMAGE-EXTRA={sorted(onlyt)}"
        print(line)
        # DWARF: for OURS-EXTRA regs, find def (last write before call) and next use after call.
        # NB: this is a straight-line (fall-through) scan, not a full CFG walk, so it must stop at
        # any block terminator (ret/jmp/hlt/ud2): control cannot fall through one. Without this it
        # mis-reports epilogue `popq` restores as defs (phantom "def -> use-after@?").
        def _term(j):
            mn=b[j][1]
            return mn in ("ret","retq","hlt","ud2") or mn in ("jmp","jmpq") or mn.startswith("jmp")
        for reg in sorted(onlyb):
            dpos=None
            for j in range(bc[k]-1,-1,-1):   # exclude the call itself; stop before a terminator
                if _term(j): break
                _,w=rw(b[j][1],split_ops(b[j][2]))
                if reg in w: dpos=b[j][0]; break
            upos=None
            for j in range(bc[k]+1,len(b)):
                if _term(j): break
                rr,_=rw(b[j][1],split_ops(b[j][2]))
                if reg in rr: upos=b[j][0]; break
            dl=dw.get(dpos,"?") if dpos is not None else "?"
            ul=dw.get(upos,"?") if upos is not None else "?"
            ds=f"0x{dpos:x}" if dpos is not None else "?"
            us=f"0x{upos:x}" if upos is not None else "?"
            print(f"       OURS {reg}: def@{ds} [{dl}] -> use-after@{us} [{ul}]")

if __name__=="__main__":
    main()
