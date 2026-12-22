import sys,re
import os
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'fvscan.py')).read().split('def modules')[0])
def files(b):
    for m in re.finditer(rb'_FVH',b):
        f=m.start()-40; L=int.from_bytes(b[f+32:f+40],'little'); h=int.from_bytes(b[f+48:f+50],'little'); e=int.from_bytes(b[f+52:f+54],'little')
        if not 0<L<=len(b): continue
        o=f+h if not e else f+e+int.from_bytes(b[f+e+16:f+e+20],'little'); o=f+((o-f+7)&~7)
        while o<f+L-24:
            s=int.from_bytes(b[o+20:o+23],'little')
            if s in(0,0xffffff) or s<24: break
            yield o,s,b[o+18]; o=f+((o+s-f+7)&~7)
def secs(d):
    o=24
    while o+4<=len(d):
        s=int.from_bytes(d[o:o+3],'little')
        if s<4: break
        yield d[o+3],d[o+4:o+s]; o+=(s+3)&~3
def mods(p):
    b=load(p)
    for o,s,t in files(b):
        d=b[o:o+s]; n=pe=None
        for k,c in secs(d):
            if k==0x15: n=c.decode('utf-16-le').rstrip('\0')
            if k in(0x10,0x12): pe=c
        if n and pe: yield n,pe
if __name__=='__main__':
    want=sys.argv[3:]
    for n,pe in mods(sys.argv[1]):
        if n in want: open(f'{sys.argv[2]}/{n}.efi','wb').write(pe); print(n,len(pe),pe[:2])
