import os
import re,sys,struct,subprocess
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import qfw_sym, qfw_mem
SNAP="clang-llvmorg-24-init-211-g4584a648-1"
TGT=f"out/{SNAP}/diff/tgt/QemuFwCfgAcpiPlatform.efi"
TS=f"out/{SNAP}/diff/QemuFwCfgAcpiPlatform.tgt.s"
OBJ="edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64/OvmfPkg/AcpiPlatformDxe/AcpiPlatformDxe/OUTPUT/QemuFwCfgAcpi.obj"
LO,HI=0x6883,0x898a
INSTALL_START=0x6883; INSTALL_BUILT_END=0x898c
STRLO,STRSZ=0x916f,0x20bc           # .rodata.str1.1 (built==image, shift0)
TBL=0xb688; TBLEND=0xb6ac           # .rodata.InstallQemuFwCfgTables
# --- symbol resolver (image VA -> (name,off)) ---
SY=qfw_sym.parse()
def img_addr(a,sec):
    if sec=='text' and a>INSTALL_START: return a-2   # .text after Install shifts -2
    return a                                         # rodata/data/bss unshifted
TEXT=sorted([(img_addr(a,'text'),(0x2107 if n=='InstallQemuFwCfgTables' else s),n) for (n,a,s,sec) in SY if sec=='text' and n],key=lambda x:x[0])  # Install image size 0x2107 (built is +2)
DATA=sorted([(img_addr(a,sec),s,n,sec) for (n,a,s,sec) in SY if sec in('rodata','data','bss') and n],key=lambda x:x[0])
def resolve_text(va):
    for a,s,n in TEXT:
        if a<=va<a+s: return n,va-a
    return None,None
DATA_DELTA=0x40   # .efi .data/.bss = .map + 0x40 (.rodata folded into .text at offset 0)
EFI_DATA_RVA=0xb800
def resolve_data(va):
    mva = va-DATA_DELTA if va>=EFI_DATA_RVA else va
    for a,s,n,sec in DATA:
        if a<=mva<a+s: return n,mva-a
    return None,None
# --- strings from obj (content + .L names) ---
def obj_strings():
    syms={}
    out=subprocess.check_output(["readelf","-sW",OBJ],text=True)
    for ln in out.splitlines():
        m=re.match(r'\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+OBJECT\s+LOCAL\s+\S+\s+(\d+)\s+(\.L\S+)',ln)
        if m: syms[m.group(4)]=(int(m.group(1),16),int(m.group(2)),m.group(3))
    out=subprocess.check_output(["readelf","-SW",OBJ],text=True)
    secname={}
    for ln in out.splitlines():
        m=re.match(r'\s*\[\s*(\d+)\]\s+(\.rodata\.str\S*)',ln)
        if m: secname[m.group(1)]=m.group(2)
    secbytes={}
    for idx,sn in secname.items():
        secbytes[sn]=sec_bytes(sn)
    n2c={}; c2n={}; n2s={}
    for n,(v,sz,sec) in syms.items():
        sn=secname.get(sec)
        if not sn: continue
        c=bytes(secbytes[sn][v:v+sz]); n2c[n]=c; c2n.setdefault(c,n); n2s[n]=(sn,sz)
    return n2c,c2n,n2s
def sec_bytes(sec):
    out=subprocess.check_output(["readelf","-x",sec,OBJ],text=True); b=bytearray()
    for ln in out.splitlines():
        m=re.match(r'\s*0x([0-9a-f]+)\s+((?:[0-9a-f]{2,8}\s+){1,4})',ln)
        if m:
            off=int(m.group(1),16); data=bytes.fromhex("".join(m.group(2).split()))
            while len(b)<off:b.append(0)
            b[off:off+len(data)]=data
    return bytes(b)
N2C,C2N,N2S=obj_strings()
MEM={}
def memget(va,n):
    b=qfw_mem.rd(TGT,va,n); return b
def match_string(va):
    # longest obj string whose bytes match image at va
    best=None
    for c,n in C2N.items():
        if len(c)==0: continue
        if memget(va,len(c))==c:
            if best is None or len(c)>len(best[0]): best=(c,n)
    return best[1] if best else None
def rn(n): return n.replace('.L.str.','.Lqs_').replace('.L__func__.','.Lqf_')
# --- disasm ---
def lines():
    res=[]
    for ln in open(TS):
        m=re.match(r'\s*([0-9a-f]+):\s+(.*)',ln)
        if not m: continue
        a=int(m.group(1),16)
        if not(LO<=a<HI): continue
        raw=m.group(2); tgt=None
        cm=re.search(r'#\s*(0x[0-9a-f]+)',raw)
        if cm: tgt=int(cm.group(1),16)
        ins=re.sub(r'\s+#.*$','',raw); ins=re.sub(r'\s+<[^>]*>','',ins).strip()
        res.append((a,ins,tgt))
    return res
L=lines()
# label set: internal branch targets
labels=set()
for a,ins,t in L:
    m=re.match(r'(?:j\w+|jmp)\s+0x([0-9a-f]+)$',ins)
    if m and LO<=int(m.group(1),16)<HI: labels.add(int(m.group(1),16))
# jump table targets also need labels
TBLTARGETS=[]
import struct as _s
def tbl_entries(base,count):
    b=qfw_mem.rd(TGT,base,count*4); return [base+_s.unpack_from('<i',b,i*4)[0] for i in range(count)]
TBL0=tbl_entries(0xb688,5); TBL1=tbl_entries(0xb69c,4)
for t in TBL0+TBL1: labels.add(t)
# --- generate ---
body=[]; unres=[]; usedstr=set()
jtbl_leaq={0xb688:'.Lqtbl0',0xb69c:'.Lqtbl1'}
for a,ins,tgt in L:
    if a in labels: body.append('    ".L%x:\\n\\t"'%a)
    mb=re.match(r'((?:j\w+|jmp))\s+0x([0-9a-f]+)$',ins)
    if mb and int(mb.group(2),16) in labels:
        body.append('    "%s .L%x\\n\\t"'%(mb.group(1),int(mb.group(2),16))); continue
    mc=re.match(r'callq\s+0x([0-9a-f]+)$',ins)
    if mc:
        t=int(mc.group(1),16); n,off=resolve_text(t)
        if n is None: unres.append(('call',hex(t),ins)); n='UNRES_%x'%t
        elif off: unres.append(('call-off',hex(t),'%s+%d'%(n,off)))
        body.append('    "callq %s\\n\\t"'%n); continue
    if "(%rip)" in ins and tgt is not None:
        if tgt in jtbl_leaq:
            body.append('    "%s\\n\\t"'%re.sub(r'-?0x[0-9a-f]+\(%rip\)',jtbl_leaq[tgt]+'(%rip)',ins)); continue
        tn,toff=resolve_text(tgt)
        if tn is not None:
            rep=tn+('+%d'%toff if toff else '')
            body.append('    "%s\\n\\t"'%re.sub(r'-?0x[0-9a-f]+\(%rip\)',rep+'(%rip)',ins)); continue
        sn=match_string(tgt)
        if sn: usedstr.add(sn); body.append('    "%s\\n\\t"'%re.sub(r'-?0x[0-9a-f]+\(%rip\)',rn(sn)+'(%rip)',ins)); continue
        dn,doff=resolve_data(tgt)
        if dn is not None:
            rep=dn+('+%d'%doff if doff else '')
            body.append('    "%s\\n\\t"'%re.sub(r'-?0x[0-9a-f]+\(%rip\)',rep+'(%rip)',ins)); continue
        unres.append(('rip',hex(tgt),ins)); body.append('    "%s /*UNRES*/\\n\\t"'%ins); continue
    if mb: unres.append(('outjmp',ins,'')); body.append('    "/*OUT*/%s\\n\\t"'%ins); continue
    body.append('    "%s\\n\\t"'%ins)
# jump tables in .rodata.InstallQemuFwCfgTables
body.append('    ".section .rodata.InstallQemuFwCfgTables,\\"a\\",@progbits\\n\\t"')
body.append('    ".p2align 2, 0x0\\n\\t"')
body.append('    ".Lqtbl0:\\n\\t"')
for t in TBL0: body.append('    ".long .L%x-.Lqtbl0\\n\\t"'%t)
body.append('    ".Lqtbl1:\\n\\t"')
for t in TBL1: body.append('    ".long .L%x-.Lqtbl1\\n\\t"'%t)
# strings
bysec={}
for n in usedstr: bysec.setdefault(N2S[n][0],[]).append(n)
for sn in sorted(bysec):
    ent=2 if 'str2.2' in sn else 1
    body.append('    ".section %s,\\"aMS\\",@progbits,%d\\n\\t"'%(sn,ent))
    for n in sorted(bysec[sn],key=lambda x:N2C[x]):
        body.append('    "%s:\\n\\t"'%rn(n)); body.append('    ".byte %s\\n\\t"'%", ".join("0x%02x"%x for x in N2C[n]))
body.append('    ".text\\n\\t"')
(os.makedirs('work/asmlift',exist_ok=True) or open('work/asmlift/qfw_body.txt','w')).write("\n".join(body))
sys.stderr.write("insns=%d used-strings=%d unresolved=%d\n"%(len(L),len(usedstr),len(unres)))
sys.stderr.write("TBL0 targets=%s\nTBL1 targets=%s\n"%([hex(x) for x in TBL0],[hex(x) for x in TBL1]))
for u in unres[:40]: sys.stderr.write("  UNRES %s\n"%str(u))
