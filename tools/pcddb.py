#!/usr/bin/env python3
"""Decode the PEI and DXE dynamic-PCD databases in an edk2 .fd (from the PcdPeim/PcdDxe FFS files).

usage: pcddb.py <image.fd> [<edk2 Build/.../X64 dir to name tokens from>]

Lists, per database, every local token: token number (PEI tokens are 1..N, DXE tokens follow),
PCD type (DATA/HII/VPD/STRING), datum type, and the default value (DATA) or size (pointers).
With a build directory, token numbers are named from the `_PCD_TOKEN_<Name>  <n>U` defines that
edk2 writes into each module's AutoGen.h (only meaningful for an image from that same build).
"""
import glob
import lzma
import os
import re
import struct
import sys
import uuid

SIG = uuid.UUID("3C7D193C-682C-4C14-A68F-552DEA4F437E").bytes_le
LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
PCD_TYPES = {0x0: "DATA", 0x8: "HII", 0x4: "VPD", 0x1: "STRING", 0xC: "HII|VPD"}
DATUM = {0x0: "PTR", 0x1: "U8", 0x2: "U16", 0x4: "U32", 0x8: "U64"}
HDR = struct.Struct("<16sIIQII7I3H6x")


def blobs(fd):
    data = open(fd, "rb").read()
    out, i = [data], 0
    while (i := data.find(LZMA_GUID, i)) >= 0:
        off = int.from_bytes(data[i + 16:i + 18], "little")
        try:
            out.append(lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(data[i - 4 + off:]))
        except lzma.LZMAError:
            pass
        i += 16
    return out


def databases(fd):
    seen = []
    for b in blobs(fd):
        i = 0
        while (i := b.find(SIG, i)) >= 0:
            db = b[i:]
            f = HDR.unpack_from(db)
            length = f[2]
            if 0 < length < 0x10000 and db[:length] not in seen:
                seen.append(db[:length])
            i += 16
    return seen


def decode(db):
    (sig, ver, length, sku, lenall, uninit, ltt, exmap, guidt, strt, sizet, skut, namet,
     ltcount, excount, guidcount) = HDR.unpack_from(db)
    toks = []
    for k in range(ltcount):
        v = struct.unpack_from("<I", db, ltt + 4 * k)[0]
        ptype = (v >> 28) & 0xF
        datum = (v >> 24) & 0xF
        boolean = bool((v >> 20) & 1)
        off = v & 0xFFFFF
        t = {"idx": k, "type": PCD_TYPES.get(ptype, hex(ptype)),
             "datum": "BOOL" if boolean else DATUM.get(datum, hex(datum)), "off": off}
        if t["type"] == "DATA" and datum in (1, 2, 4, 8):
            t["value"] = int.from_bytes(db[off:off + datum], "little") if off + datum <= length else "uninit"
        toks.append(t)
    guids = [str(uuid.UUID(bytes_le=db[guidt + 16 * k:guidt + 16 * k + 16])).upper()
             for k in range(guidcount)]
    exs = [struct.unpack_from("<IHH", db, exmap + 8 * k) for k in range(excount)]
    return {"version": ver, "length": length, "uninit": uninit, "tokens": toks,
            "guids": guids, "ex": exs}


def names(builddir):
    found = {}
    for h in glob.glob(os.path.join(builddir, "**/AutoGen.h"), recursive=True):
        for m in re.finditer(r"#define _PCD_TOKEN_(\w+)\s+(\d+)U", open(h, errors="replace").read()):
            n = int(m[2])
            if n:
                found.setdefault(n, set()).add(m[1])
    return found


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    named = names(sys.argv[2]) if len(sys.argv) > 2 else {}
    base = 0
    for db in databases(sys.argv[1]):
        d = decode(db)
        print(f"# DB len={d['length']:#x} uninit={d['uninit']:#x} tokens={len(d['tokens'])} "
              f"ex={len(d['ex'])} guids={len(d['guids'])}")
        for t in d["tokens"]:
            n = base + t["idx"] + 1
            val = t.get("value", "")
            val = f"{val:#x}" if isinstance(val, int) else val
            nm = ",".join(sorted(named.get(n, [])))
            print(f"  {n:3} {t['type']:<6} {t['datum']:<4} off={t['off']:#06x} {val:<20} {nm}")
        for ex in d["ex"]:
            print(f"  ex token={ex[0]:#x} local={ex[1]} guid={d['guids'][ex[2]] if ex[2] < len(d['guids']) else ex[2]}")
        base += len(d["tokens"])


if __name__ == "__main__":
    main()
