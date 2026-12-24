#!/usr/bin/env python3
"""Compare freshly built edk2 modules against the modules in a target firmware image.

usage: compare.py <target.fd> <builddir> [Module...]

<builddir> holds <BaseName>.efi files (edk2 Build/.../X64/*.efi). Modules are matched by UI name.
A UI name that appears in more than one FFS file of the target (CpuMpPei, CpuDxe: an MP and a
single-processor copy with different FILE_GUIDs) is compared per copy, against the build's
<BaseName>_<FILE_GUID>.efi, and reported as <BaseName>@<first 8 hex digits of the GUID>.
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


def guid_str(g):
    a, b, c = struct.unpack_from("<IHH", g)
    return f"{a:08X}-{b:04X}-{c:04X}-{g[8:10].hex().upper()}-{g[10:16].hex().upper()}"


def mods_with_guid(fd):
    """(file GUID string, UI name, PE) for every FFS file with a UI name and a PE/TE section."""
    b = extract.load(fd)
    for o, s, _t in extract.files(b):
        d = b[o:o + s]
        n = pe = None
        for k, c in extract.secs(d):
            if k == 0x15:
                n = c.decode("utf-16-le").rstrip("\0")
            if k in (0x10, 0x12):
                pe = c
        if n and pe:
            yield guid_str(d[:16]), n, pe


def built_path(bdir, name, guid):
    """The build's per-FILE_GUID output for a duplicated module (case-insensitive GUID), or None."""
    want = f"{name}_{guid}.efi".lower()
    for f in os.listdir(bdir):
        if f.lower() == want:
            return os.path.join(bdir, f)
    return None


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    fd, bdir, want = sys.argv[1], sys.argv[2], set(sys.argv[3:])
    copies = {}
    for g, n, pe in mods_with_guid(fd):
        copies.setdefault(n, []).append((g, pe))
    target, paths, guids = {}, {}, {}
    for n, cs in copies.items():
        if len(cs) == 1:
            target[n] = cs[0][1]
            paths[n] = os.path.join(bdir, n + ".efi")
            guids[n] = cs[0][0]
        else:
            for g, pe in cs:
                key = f"{n}@{g[:8]}"
                target[key] = pe
                paths[key] = built_path(bdir, n, g) or os.path.join(bdir, f"{n}_{g}.efi")
                guids[key] = g
    # Our assembled FV (if built): each XIP PEIM's GenFv-rebased ImageBase, keyed by FILE_GUID.
    # Lets a REBASED module report its FV-placement delta vs the target (0 = placed identically in
    # the FV; nonzero = it sits downstream of an oversized DIFF PEIM that shifted the XIP layout).
    ourfv = {}
    ovmf = os.path.join(bdir, "OVMF.fd")
    if os.path.exists(ovmf):
        for g, _n, pe in mods_with_guid(ovmf):
            if pe[:2] == b"MZ":
                ourfv[g] = image_base(pe)
    counts = {}
    for n in sorted(target):
        if want and n not in want and n.split("@")[0] not in want:
            continue
        p = paths[n]
        if not os.path.exists(p):
            if want:
                print(f"{n:40} NOT BUILT")
            continue
        a, b = target[n], open(p, "rb").read()
        if a == b:
            status = "IDENTICAL"
        elif len(a) == len(b) and a[:2] == b"MZ" and rebase(b, image_base(a)) == a:
            ofv = ourfv.get(guids.get(n))
            if ofv is None:
                fv = ""  # no assembled OVMF.fd to compare FV placement against
            elif ofv == image_base(a):
                fv = "; FV-placed (byte-identical in the assembled FV)"
            else:
                fv = f"; FV delta {ofv - image_base(a):+#x} (downstream of an oversized DIFF PEIM)"
            status = f"REBASED (identical once relocated to the target's XIP address{fv})"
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
