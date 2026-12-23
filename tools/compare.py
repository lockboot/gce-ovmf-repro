#!/usr/bin/env python3
"""Compare freshly built edk2 modules against the modules in a target firmware image.

usage: compare.py <target.fd> <builddir> [Module...]

<builddir> holds <BaseName>.efi files (edk2 Build/.../X64/*.efi). Modules are matched by UI name.
Per module prints: IDENTICAL; REBASED (an XIP PEIM equal to the target once relocated to the
target's ImageBase, so it follows from the FV layout); or the size of each and the number/first offset of differing bytes,
plus which PE section the first difference falls in.
"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import importlib.util

spec = importlib.util.spec_from_file_location(
    "extract", os.path.join(os.path.dirname(os.path.abspath(__file__)), "extract-modules.py"))
extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract)


def sections(pe):
    """[(name, file_off, file_size)] for a PE32+ or TE image; [] if unparseable."""
    if pe[:2] == b"MZ":
        e = struct.unpack_from("<I", pe, 0x3C)[0]
        nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
        off = e + 24 + optsz
    elif pe[:2] == b"VZ":
        nsec = pe[4]
        off = 40
    else:
        return []
    out = []
    for i in range(nsec):
        name, _vs, _va, rs, ro = struct.unpack_from("<8sIIII", pe, off + 40 * i)
        out.append((name.rstrip(b"\0").decode(errors="replace"), ro, rs))
    return out


def where(pe, off):
    for name, ro, rs in sections(pe):
        if ro <= off < ro + rs:
            return name
    return "hdr"


def rebase(pe, new_base):
    """pe (PE32+) relocated to new_base by its .reloc DIR64 entries, or None if not applicable.

    XIP PEIMs in the target are rebased by GenFv to their place in the FV, which depends on the sizes
    of everything before them; a built module equal to the target after rebasing is reproduced."""
    if pe[:2] != b"MZ":
        return None
    e = struct.unpack_from("<I", pe, 0x3C)[0]
    opt = e + 24
    if struct.unpack_from("<H", pe, opt)[0] != 0x20B:
        return None
    base = struct.unpack_from("<Q", pe, opt + 24)[0]
    rva, size = struct.unpack_from("<II", pe, opt + 112 + 5 * 8)
    nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
    secs = [struct.unpack_from("<8xIIII", pe, e + 24 + optsz + 40 * i) for i in range(nsec)]

    def off(r):
        for _vs, va, rs, ro in secs:
            if va <= r < va + rs:
                return ro + r - va
        return r if r < len(pe) else None  # header-resident (TE-style images keep RVA == file offset)

    out = bytearray(pe)
    struct.pack_into("<Q", out, opt + 24, new_base)
    delta = new_base - base
    p = off(rva) if size else 0
    if p is None:
        return None
    end = p + size
    while p < end:
        page, blk = struct.unpack_from("<II", pe, p)
        if blk < 8:
            break
        for i in range((blk - 8) // 2):
            ent = struct.unpack_from("<H", pe, p + 8 + 2 * i)[0]
            typ, o = ent >> 12, ent & 0xFFF
            if typ == 0:
                continue
            if typ != 10:
                return None
            fo = off(page + o)
            v = struct.unpack_from("<Q", out, fo)[0]
            struct.pack_into("<Q", out, fo, (v + delta) & (2**64 - 1))
        p += blk
    return bytes(out)


def image_base(pe):
    e = struct.unpack_from("<I", pe, 0x3C)[0]
    return struct.unpack_from("<Q", pe, e + 48)[0]


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    fd, bdir, want = sys.argv[1], sys.argv[2], set(sys.argv[3:])
    target = {}
    for n, pe in extract.mods(fd):
        target.setdefault(n, pe)
    counts = {}
    for n in sorted(target):
        if want and n not in want:
            continue
        p = os.path.join(bdir, n + ".efi")
        if not os.path.exists(p):
            if want:
                print(f"{n:40} NOT BUILT")
            continue
        a, b = target[n], open(p, "rb").read()
        if a == b:
            status = "IDENTICAL"
        elif len(a) == len(b) and a[:2] == b"MZ" and rebase(b, image_base(a)) == a:
            status = "REBASED (identical once relocated to the target's XIP address)"
        else:
            diff = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
            first = diff[0] if diff else min(len(a), len(b))
            status = (f"DIFF target={len(a)} built={len(b)} ndiff={len(diff)} "
                      f"first=0x{first:x} ({where(a, first)})")
        counts[status.split()[0]] = counts.get(status.split()[0], 0) + 1
        print(f"{n:40} {status}")
    print(counts)


if __name__ == "__main__":
    main()
