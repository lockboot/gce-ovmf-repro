#!/usr/bin/env python3
"""Shape diff of one function, target vs built: registers and stack offsets masked.

usage: shapediff.py <target.efi> <built.efi> <tgt_start> <tgt_end> <built_start> <built_end> [--ctx N]

fndiff.sh masks only layout operands, so a function whose register allocation or frame
differs shows as almost entirely different. This masks every register (to its width class),
every displacement and immediate except small ones used as field offsets in non-stack memory
operands, and branch/call targets, then diffs with difflib. Each non-equal block prints the
raw target and built instructions with addresses and with rip-relative strings resolved, so
the remaining blocks are real instruction-selection or control-flow differences.
"""
import difflib
import re
import shutil
import struct
import subprocess
import sys


def pe_sections(path):
    d = open(path, 'rb').read()
    pe = struct.unpack_from('<I', d, 0x3c)[0]
    nsec = struct.unpack_from('<H', d, pe + 6)[0]
    opt = struct.unpack_from('<H', d, pe + 20)[0]
    off = pe + 24 + opt
    secs = []
    for i in range(nsec):
        name, vsz, va, rsz, rptr = struct.unpack_from('<8sIIII', d, off + 40 * i)
        secs.append((va, max(vsz, rsz), rptr, rsz))
    return d, secs


def cstr(img, rva):
    d, secs = img
    for va, sz, rptr, rsz in secs:
        if va <= rva < va + sz and rva - va < rsz:
            o = rptr + rva - va
            e = d.find(b'\0', o, o + 200)
            if e > o:
                s = d[o:e]
                if all(32 <= c < 127 or c in (9, 10) for c in s) and len(s) >= 3:
                    return s.decode().replace('\n', '\\n')
    return None


INS = re.compile(r'^\s*([0-9a-f]+):\s+(.*)$')


def dis(path, a, b):
    tool = 'llvm-objdump' if shutil.which('llvm-objdump') else 'objdump'
    out = subprocess.run([tool, '-d', '--no-show-raw-insn', '--start-address=0x' + a,
                          '--stop-address=0x' + b, path], capture_output=True, text=True).stdout
    res = []
    for ln in out.splitlines():
        m = INS.match(ln)
        if not m:
            continue
        txt = m.group(2).strip()
        if txt.startswith('int3') or txt == 'nop' or txt.startswith('nop'):
            continue
        res.append((int(m.group(1), 16), txt))
    return res


REG = re.compile(r'%(r[0-9]+[dwb]?|[re]?[abcd]x|[abcd][lh]|[re]?(?:si|di|bp|sp)|(?:si|di|bp|sp)l|xmm[0-9]+|ymm[0-9]+)')


def regclass(r):
    if r.startswith('xmm') or r.startswith('ymm'):
        return 'X'
    if r in ('rsp', 'esp', 'sp', 'spl'):
        return 'SP'
    if re.match(r'r[0-9]+$', r) or (len(r) == 3 and r[0] == 'r'):
        return 'Q'
    if r.endswith('d') or (len(r) == 3 and r[0] == 'e'):
        return 'D'
    if r.endswith('w') or r in ('ax', 'bx', 'cx', 'dx', 'si', 'di', 'bp'):
        return 'W'
    return 'B'


def mask(txt):
    t = re.sub(r'\s+#.*', '', txt)
    t = re.sub(r'^(call\w*|j\w+)\s+(0x)?[0-9a-f]+\b.*', r'\1 @', t)
    t = re.sub(r'-?0x[0-9a-f]+\(%rip\)', '@(%rip)', t)
    t = re.sub(r'-?0x[0-9a-f]+\((%rsp)', r'S(\1', t)
    t = REG.sub(lambda m: '%' + regclass(m.group(1)), t)
    t = re.sub(r'\$-?0x[0-9a-f]+', '$i', t)
    t = re.sub(r'\$-?[0-9]+', '$i', t)
    return t


def annotate(img, txt):
    m = re.search(r'#\s*0x([0-9a-f]+)', txt)
    if m:
        s = cstr(img, int(m.group(1), 16))
        if s:
            return txt + "   ; '" + s[:70] + "'"
    return txt


def main():
    a = sys.argv[1:]
    ctx = 0
    if '--ctx' in a:
        i = a.index('--ctx')
        ctx = int(a[i + 1])
        del a[i:i + 2]
    tgt, blt, ts, te, bs, be = a
    ti, bi = pe_sections(tgt), pe_sections(blt)
    T, B = dis(tgt, ts, te), dis(blt, bs, be)
    tm, bm = [mask(x[1]) for x in T], [mask(x[1]) for x in B]
    sm = difflib.SequenceMatcher(None, tm, bm, autojunk=False)
    print('### target %d insns, built %d insns, shape-equal %d' % (
        len(T), len(B), sum(n for _, _, n in sm.get_matching_blocks())))
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        print('---- %s t[%d:%d] b[%d:%d]' % (tag, i1, i2, j1, j2))
        for k in range(max(0, i1 - ctx), i1):
            print('    t %5x  %s' % (T[k][0], annotate(ti, T[k][1])))
        for k in range(i1, i2):
            print('  < t %5x  %s' % (T[k][0], annotate(ti, T[k][1])))
        for k in range(j1, j2):
            print('  > b %5x  %s' % (B[k][0], annotate(bi, B[k][1])))


if __name__ == '__main__':
    main()
