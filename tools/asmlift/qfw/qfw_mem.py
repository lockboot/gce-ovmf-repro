import struct,sys
def secs(fn):
    d=open(fn,'rb').read(); pe=struct.unpack_from('<I',d,0x3c)[0]; c=pe+4
    ns=struct.unpack_from('<H',d,c+2)[0]; opt=struct.unpack_from('<H',d,c+16)[0]; o=c+20+opt; S=[]
    for i in range(ns):
        va,=struct.unpack_from('<I',d,o+12); vs,=struct.unpack_from('<I',d,o+8); rs,=struct.unpack_from('<I',d,o+16); pr,=struct.unpack_from('<I',d,o+20); S.append((va,vs,rs,pr)); o+=40
    return d,S
def rd(fn,lo,n):
    d,S=secs(fn)
    for va,vs,rs,pr in S:
        if va<=lo<va+max(vs,rs): return d[pr+(lo-va):pr+(lo-va)+n]
    return b''
