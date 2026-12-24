#!/usr/bin/env python3
"""gapwalk.py: for a function-exact, placeable-order-correct module, compare the GAPS between
consecutive placeable functions (image vs ours) to locate mis-ordered tiny (<5-insn) stubs and the
alignment padding that targetorder/funcmatch exclude -- the source of the per-module +128 .text size.

Method (lane1): at 100% placeable order every placeable function's address is known on both sides. The
bytes BETWEEN two consecutive placeable functions are exactly the tiny stubs + padding that sit there.
Decode the image's gap (stub kinds + int3/nop padding) and list our map symbols in the same gap; a gap
whose size/content differs is a lead, and within one gap the stub kinds+counts are usually unambiguous.

usage:  python3 -I gapwalk.py <Module> [--snap S]
Run from the repo root after `make build`.
"""
import subprocess, re, os, sys, glob, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BR = "edk2/Build/OvmfX64/DEBUG_CLANGDWARF"


def sh(c):
    return subprocess.run(c, shell=True, capture_output=True, text=True).stdout


def disasm(efi, lo, hi):
    out = sh(f"objdump -d --no-show-raw-insn --start-address={lo} --stop-address={hi} {efi}")
    return [(int(m[1], 16), re.sub(r"\s+", " ", m[2]).strip())
            for m in (re.match(r"\s*([0-9a-f]+):\t(.*)", l) for l in out.splitlines()) if m]


def norm(ins):
    s = re.sub(r"#.*", "", ins).strip()
    s = re.sub(r"0x[0-9a-f]+\(%rip\)", "RIP", s)
    s = re.sub(r"(call|callq|jmp|jmpq|j[a-z]+)\s+0x[0-9a-f]+", r"\1 T", s)
    s = re.sub(r"\b0x[0-9a-f]{4,}\b", "IMM", s)
    return s


def sec_va_size(efi, name=".text"):
    for l in sh(f"objdump -h {efi}").splitlines():
        p = l.split()
        if len(p) >= 4 and p[1] == name:
            return int(p[3], 16), int(p[2], 16)   # vma, size
    return None, None


def decode_gap(b):
    """Classify a gap's raw bytes into stub kinds + padding."""
    kinds = []
    i = 0
    while i < len(b):
        if b[i:i+3] == bytes([0xb0, 0x01, 0xc3]): kinds.append("mov_al_1;ret"); i += 3
        elif b[i:i+3] == bytes([0x31, 0xc0, 0xc3]): kinds.append("xor_eax;ret"); i += 3
        elif b[i:i+3] == bytes([0x32, 0xc0, 0xc3]): kinds.append("xor_al;ret"); i += 3
        elif b[i] == 0xc3: kinds.append("ret"); i += 1
        elif b[i] == 0xcc:
            j = i
            while j < len(b) and b[j] == 0xcc: j += 1
            kinds.append(f"int3x{j-i}"); i = j
        elif b[i] == 0x90:
            j = i
            while j < len(b) and b[j] == 0x90: j += 1
            kinds.append(f"nopx{j-i}"); i = j
        else:
            j = i
            while j < len(b) and b[j] not in (0xcc, 0x90, 0xc3): j += 1
            kinds.append(f"code[{j-i}B]"); i = j
    return kinds


def main():
    mod = sys.argv[1]
    snap = sys.argv[sys.argv.index("--snap")+1] if "--snap" in sys.argv else None
    # resolve built efi + map via copyresolve
    outdir = sorted(glob.glob("out/clang*"))[0]
    rv = sh(f"python3 -I tools/copyresolve.py {outdir} {BR} {mod}")
    kv = dict(l.split("=", 1) for l in rv.splitlines() if "=" in l)
    builtefi = f"{BR}/X64/{kv['BUILTEFI']}.efi"
    mapf = kv["MAP"]
    # extract image copy
    imgdir = f"/tmp/gapwalk.{mod}"; os.makedirs(imgdir, exist_ok=True)
    spec = importlib.util.spec_from_file_location("ex", "tools/extract-modules.py")
    ex = importlib.util.module_from_spec(spec); spec.loader.exec_module(ex)
    base = kv["BUILTEFI"].split("_")[0]
    imgefi = None
    for n, pe in ex.mods(open_fd()):
        if n == base:
            imgefi = f"{imgdir}/{base}.efi"; open(imgefi, "wb").write(pe)
    if not imgefi:
        print("could not extract image copy"); return
    # sections
    ivma, isz = sec_va_size(imgefi); ovma, osz = sec_va_size(builtefi)
    print(f"{mod}: our .text {hex(osz)} vs image {hex(isz)}  (delta {osz-isz:+d})  img VA {hex(ivma)}")
    idis = disasm(imgefi, ivma, ivma+isz); ins_img = {a: s for a, s in idis}
    odis = disasm(builtefi, ovma, ovma+osz)
    imgstream = "\n".join(norm(s) for _, s in idis)
    # map .text symbols (name, our addr, size)
    syms = []
    for line in open(mapf):
        p = line.split()
        if len(p) == 5 and re.match(r'^[0-9a-f]+$', p[0]) and re.match(r'^[A-Za-z_]\w*$', p[4]):
            a = int(p[0], 16); sz = int(p[2], 16)
            # keep size-0 symbols too (NASM asm funcs like TdCall/TdVmCall* carry no .map size);
            # they are the hidden tiny/asm stubs that drive the +128, so they must appear in gaps.
            if a < ovma+osz: syms.append((a, sz, p[4] if sz else p[4] + "(sz0)"))
    syms = sorted(set(syms))
    obyaddr = {a: s for a, s in odis}
    # content-match each sized (>=5-insn) placeable function to a unique image address
    pairs = []
    for a, sz, nm in syms:
        body = [norm(obyaddr[k]) for k in sorted(obyaddr) if a <= k < a+sz]
        if len(body) < 5: continue
        bs = "\n".join(body)
        if imgstream.count(bs) != 1: continue
        # image start addr of this body
        pos = imgstream.index(bs)
        iaddr = idis[imgstream[:pos].count("\n")][0]
        pairs.append((a, iaddr, sz, nm))
    pairs.sort(key=lambda x: x[1])  # by image addr
    idata = open(imgefi, "rb").read(); odata = open(builtefi, "rb").read()
    # compute vma->fileoff for both (.text fileoff)
    def fileoff(efi):
        for l in sh(f"objdump -h {efi}").splitlines():
            p = l.split()
            if len(p) >= 6 and p[1] == ".text": return int(p[3],16)-int(p[5],16)
        return 0
    ivf = fileoff(imgefi); ovf = fileoff(builtefi)
    print("=== mismatched gaps (image gap != our gap) ===")
    for (oa, ia, sz, nm), (oa2, ia2, sz2, nm2) in zip(pairs, pairs[1:]):
        ig = idata[ia+sz-ivf: ia2-ivf]; og = odata[oa+sz-ovf: oa2-ovf]
        if ig == og: continue
        gapsyms = [n for (a, s, n) in syms if oa+sz <= a < oa2]
        print(f"\n after {nm} / before {nm2}:  img gap {len(ig)}B, our gap {len(og)}B")
        print(f"   img: {decode_gap(ig)}")
        print(f"   our: {decode_gap(og)}  map-syms: {gapsyms}")


def open_fd():
    return "images/gce-ovmf-tdx-624ac419.fd"


if __name__ == "__main__":
    main()
