#!/usr/bin/env python3
"""Extract the GCE modules that have no source in the tree from a published GCE OVMF image.

usage: extract-blobs.py <image.fd> <edk2 tree>

Writes, next to the committed binary INFs (PATCHES.md F2/F4), the files they reference:
  GooglePkg/PvUefiPei/PvUefiPei.{efi,depex}
  GooglePkg/PvUefiRuntimeDxe/PvUefiRuntimeDxe.{efi,depex}
  SecurityPkg/Tcg/TrEEAcpi/TrEEAcpi.{efi,depex,aml}
  OvmfPkg/Csm/Csm16/Csm16.bin
These are Google's binaries, taken from the image at build time and never committed. Each one is a
gap in the from-source reproduction; delete its entry here once its source is reconstructed.
"""
import lzma
import os
import sys
import uuid

LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le

# FFS file GUID -> (destination dir, base name, {section type: extension})
BLOBS = {
    "B1517C78-F518-42E5-B270-F4B1F402E53C": ("GooglePkg/PvUefiPei", "PvUefiPei", {0x10: "efi", 0x1B: "depex"}),
    "4CF92BEA-7BC3-4537-AF26-16C5D6AC71BB": ("GooglePkg/PvUefiRuntimeDxe", "PvUefiRuntimeDxe", {0x10: "efi", 0x13: "depex"}),
    "162E53E0-6597-40D9-96D1-8D13F0F656E4": ("SecurityPkg/Tcg/TrEEAcpi", "TrEEAcpi", {0x10: "efi", 0x13: "depex", 0x19: "aml"}),
    "1547B4F3-3E8A-4FEF-81C8-328ED647AB1A": ("OvmfPkg/Csm/Csm16", "Csm16", {0x19: "bin"}),
}


def volumes(data):
    out, i = [data], 0
    while (i := data.find(LZMA_GUID, i)) >= 0:
        off = int.from_bytes(data[i + 16:i + 18], "little")
        try:
            out.append(lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(data[i - 4 + off:]))
        except lzma.LZMAError:
            pass
        i += 16
    return out


def sections(ffs):
    o = 24
    while o + 4 <= len(ffs):
        size = int.from_bytes(ffs[o:o + 3], "little")
        if size < 4:
            break
        yield ffs[o + 3], ffs[o + 4:o + size]
        o = (o + size + 3) & ~3


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    fd, tree = sys.argv[1], sys.argv[2]
    todo = dict(BLOBS)
    for blob in volumes(open(fd, "rb").read()):
        for guid in list(todo):
            # The GUID can also occur as data (e.g. a driver that looks the file up); take the
            # occurrence with a valid FFS header: state byte 0xF8 and a size that fits.
            j, size = -1, 0
            k = 0
            while (k := blob.find(uuid.UUID(guid).bytes_le, k)) >= 0:
                sz = int.from_bytes(blob[k + 20:k + 23], "little")
                if blob[k + 23] == 0xF8 and 24 < sz <= len(blob) - k:
                    j, size = k, sz
                    break
                k += 16
            if j < 0:
                continue
            ffs = blob[j:j + size]
            d, base, want = todo.pop(guid)
            os.makedirs(os.path.join(tree, d), exist_ok=True)
            got = set()
            for typ, body in sections(ffs):
                if typ in want and typ not in got:
                    path = os.path.join(tree, d, f"{base}.{want[typ]}")
                    open(path, "wb").write(body)
                    got.add(typ)
                    print(f"{path} {len(body)}")
            missing = set(want) - got
            if missing:
                sys.exit(f"{base}: sections {sorted(hex(m) for m in missing)} not found")
    if todo:
        sys.exit(f"not found in image: {sorted(todo)}")


if __name__ == "__main__":
    main()
