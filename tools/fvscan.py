#!/usr/bin/env python3
"""List the modules and build paths in an edk2 firmware image (.fd), and diff two images.

usage: fvscan.py <a.fd> [b.fd]

Reads the raw image and every LZMA-compressed section in it. Module names come from the UI
sections, build paths from the debug entries that a DEBUG build leaves in each module. Images from
GCE: https://storage.googleapis.com/gce_tcb_integrity/ovmf_x64_csm/<sha384>.fd
"""
import lzma
import re
import sys
import uuid

LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le


def load(path):
    data = open(path, "rb").read()
    out, i = [data], 0
    while (i := data.find(LZMA_GUID, i)) >= 0:
        offset = int.from_bytes(data[i + 16 : i + 18], "little")
        for start in (i - 4, i - 8):  # common header, or the extended one
            try:
                d = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
                out.append(d.decompress(data[start + offset :]))
                break
            except lzma.LZMAError:
                pass
        i += 16
    return b"\n".join(out)


def modules(blob):
    names = set()
    for m in re.finditer(rb"(.{3})\x15((?:[\x20-\x7e]\x00){3,60})\x00\x00", blob, re.S):
        if int.from_bytes(m[1], "little") == 4 + len(m[2]) + 2:
            names.add(m[2].decode("utf-16-le"))
    return names


def paths(blob):
    found = re.findall(rb"[\x20-\x7e]*DEBUG/[A-Za-z0-9_]+\.dll", blob)
    return {re.sub(r"^.*?/?X64/", "", m.decode()) for m in found}


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    seen = []
    for path in sys.argv[1:]:
        blob = load(path)
        seen.append((path, modules(blob), paths(blob)))
        print(f"{path}: {len(seen[-1][1])} named modules, {len(seen[-1][2])} build paths")
    if len(seen) == 1:
        print("\n".join(sorted(seen[0][1]) + sorted(seen[0][2])))
        return
    (a, am, ap), (b, bm, bp) = seen
    for name, extra in ((a, (am - bm) | (ap - bp)), (b, (bm - am) | (bp - ap))):
        print(f"only in {name}: {sorted(extra)}")


if __name__ == "__main__":
    main()
