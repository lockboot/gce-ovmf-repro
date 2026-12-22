#!/usr/bin/env python3
"""Compare two edk2 firmware images file by file: every FFS file's bytes, matched by GUID and FV.

usage: ffscompare.py <target.fd> <built.fd>

This is the whole-image metric: it compares modules as they sit in the firmware volumes
(PEI/SEC modules already rebased for XIP, sections and FFS headers included), so a file is
IDENTICAL only if the FFS GenFds produced is byte-for-byte the target's. Also reports whether the
two images are identical as a whole.
"""
import lzma
import sys
import uuid

FV_SIG = b"_FVH"
LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le


def fvs(data, out, tag=""):
    i = 0
    while (i := data.find(FV_SIG, i)) >= 0:
        base = i - 40
        length = int.from_bytes(data[base + 32:base + 40], "little")
        hdr = int.from_bytes(data[base + 48:base + 50], "little")
        ext = int.from_bytes(data[base + 52:base + 54], "little")
        if base < 0 or not (0 < length <= len(data) - base) or hdr < 56:
            i += 4
            continue
        fv = data[base:base + length]
        name = str(uuid.UUID(bytes_le=fv[ext:ext + 16])).upper() if ext else f"@{base:#x}"
        o = (ext + int.from_bytes(fv[ext + 16:ext + 20], "little")) if ext else hdr
        o = (o + 7) & ~7
        while o + 24 <= len(fv):
            g = fv[o:o + 16]
            if g == b"\xff" * 16 and fv[o + 18] == 0xFF:
                break
            size = int.from_bytes(fv[o + 20:o + 23], "little")
            if fv[o + 19] & 1:
                size = int.from_bytes(fv[o + 24:o + 32], "little")
            if size < 24:
                break
            ffs = fv[o:o + size]
            guid = str(uuid.UUID(bytes_le=g)).upper()
            if fv[o + 18] != 0xF0:  # skip pad files
                out[(name, guid)] = ffs
            # descend into compressed sections of FV_IMAGE files
            j = 0
            while (j := ffs.find(LZMA_GUID, j)) >= 0:
                off = int.from_bytes(ffs[j + 16:j + 18], "little")
                try:
                    inner = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(ffs[j - 4 + off:])
                    fvs(inner, out)
                except lzma.LZMAError:
                    pass
                j += 16
            o = (o + size + 7) & ~7
        i = base + length
    return out


def ui(ffs):
    k = ffs.find(b"\x15", 24)
    o = 24
    while o + 4 <= len(ffs):
        sz = int.from_bytes(ffs[o:o + 3], "little")
        if sz < 4:
            break
        if ffs[o + 3] == 0x15:
            return ffs[o + 4:o + sz].decode("utf-16-le", "replace").rstrip("\0")
        o = (o + sz + 3) & ~3
    return ""


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    a_raw, b_raw = open(sys.argv[1], "rb").read(), open(sys.argv[2], "rb").read()
    a, b = fvs(a_raw, {}), fvs(b_raw, {})
    counts = {}
    for key in a:
        name = ui(a[key]) or key[1]
        if key not in b:
            status = "MISSING"
        elif a[key] == b[key]:
            status = "IDENTICAL"
        else:
            n = sum(1 for x, y in zip(a[key], b[key]) if x != y) + abs(len(a[key]) - len(b[key]))
            status = f"DIFF ({n} bytes, size {len(a[key]):#x} vs {len(b[key]):#x})"
        counts[status.split()[0]] = counts.get(status.split()[0], 0) + 1
        print(f"{name:40} {status}")
    for key in b:
        if key not in a:
            print(f"{ui(b[key]) or key[1]:40} EXTRA")
    print(counts, "| whole image:", "IDENTICAL" if a_raw == b_raw else "differs")


if __name__ == "__main__":
    main()
