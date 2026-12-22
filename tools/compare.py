#!/usr/bin/env python3
"""Compare freshly built edk2 modules against the modules in a target firmware image.

usage: compare.py <target.fd> <builddir> [Module...]

<builddir> holds <BaseName>.efi files (edk2 Build/.../X64/*.efi). Modules are matched by UI name.
Per module prints: IDENTICAL, or the size of each and the number/first offset of differing bytes,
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
