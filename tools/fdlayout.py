#!/usr/bin/env python3
"""Dump the firmware-volume layout of an edk2 .fd: FVs, FFS files in order, and their sections.

usage: fdlayout.py <image.fd> [--json]

Walks the raw image for FV headers, then recurses into GUID-defined (LZMA) sections and
FIRMWARE_VOLUME_IMAGE sections. For each FV prints offset (within its container), length,
attributes and name GUID; for each file its GUID, type, attributes, size, UI name and the section
tree (type, size, and the GUID for GUID-defined sections). The output is meant to be diffed
against the same dump of a locally built OVMF.fd to reconstruct the FDF.
"""
import json
import lzma
import struct
import sys
import uuid

FV_SIG = b"_FVH"
LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf")
FILE_TYPES = {
    0x01: "RAW", 0x02: "FREEFORM", 0x03: "SEC_CORE", 0x04: "PEI_CORE", 0x05: "DXE_CORE",
    0x06: "PEIM", 0x07: "DRIVER", 0x08: "COMBINED_PEIM_DRIVER", 0x09: "APPLICATION",
    0x0A: "MM", 0x0B: "FV_IMAGE", 0x0C: "COMBINED_MM_DXE", 0x0D: "MM_CORE",
    0x0E: "MM_STANDALONE", 0x0F: "MM_CORE_STANDALONE", 0xF0: "PAD",
}
SEC_TYPES = {
    0x01: "COMPRESSION", 0x02: "GUID_DEFINED", 0x03: "DISPOSABLE", 0x10: "PE32", 0x11: "PIC",
    0x12: "TE", 0x13: "DXE_DEPEX", 0x14: "VERSION", 0x15: "UI", 0x16: "COMPAT16",
    0x17: "FV_IMAGE", 0x18: "FREEFORM_SUBTYPE_GUID", 0x19: "RAW", 0x1B: "PEI_DEPEX",
    0x1C: "MM_DEPEX",
}


def g(b):
    return str(uuid.UUID(bytes_le=bytes(b))).upper()


def sections(data, depth=0):
    out, o = [], 0
    while o + 4 <= len(data):
        size = int.from_bytes(data[o:o + 3], "little")
        typ = data[o + 3]
        hdr = 4
        if size == 0xFFFFFF:
            size = int.from_bytes(data[o + 4:o + 8], "little")
            hdr = 8
        if size < hdr or o + size > len(data):
            break
        body = data[o + hdr:o + size]
        s = {"type": SEC_TYPES.get(typ, hex(typ)), "size": size}
        if typ == 0x15:
            s["name"] = body.decode("utf-16-le", "replace").rstrip("\0")
        elif typ == 0x14:
            s["build"] = int.from_bytes(body[:2], "little")
            s["version"] = body[2:].decode("utf-16-le", "replace").rstrip("\0")
        elif typ == 0x02:
            guid = uuid.UUID(bytes_le=bytes(body[:16]))
            off = int.from_bytes(body[16:18], "little")
            attr = int.from_bytes(body[18:20], "little")
            s["guid"] = str(guid).upper()
            s["attr"] = attr
            payload = data[o + off:o + size]
            if guid == LZMA_GUID:
                try:
                    payload = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(payload)
                    s["decompressed"] = len(payload)
                    s["children"] = sections(payload, depth + 1)
                except lzma.LZMAError as e:
                    s["error"] = str(e)
            else:
                s["children"] = sections(payload, depth + 1)
        elif typ == 0x01:
            s["children"] = []  # EFI standard compression: not expected in CLANG OVMF
        elif typ == 0x17:
            s["fvs"] = find_fvs(body)
        elif typ == 0x19 and len(body) % 16 == 0 and 0 < len(body) <= 0x400:
            s["guids"] = [g(body[k:k + 16]) for k in range(0, len(body), 16)]
        out.append(s)
        o = (o + size + 3) & ~3
    return out


def files(fv, hdrlen):
    out = []
    o = (hdrlen + 7) & ~7
    while o + 24 <= len(fv):
        name = fv[o:o + 16]
        if name == b"\xff" * 16 and fv[o + 18] == 0xFF:
            break  # free space (pad files also have an all-FF name, but a real type)
        typ = fv[o + 18]
        attr = fv[o + 19]
        size = int.from_bytes(fv[o + 20:o + 23], "little")
        hdr = 24
        if attr & 0x01:  # FFS_ATTRIB_LARGE_FILE
            size = int.from_bytes(fv[o + 24:o + 32], "little")
            hdr = 32
        if size < hdr:
            break
        f = {"off": o, "guid": g(name), "type": FILE_TYPES.get(typ, hex(typ)),
             "attr": attr, "size": size}
        if typ not in (0xF0,) and typ != 0x01:
            f["sections"] = sections(fv[o + hdr:o + size])
            for sec in walk(f["sections"]):
                if sec["type"] == "UI":
                    f["ui"] = sec["name"]
                    break
        elif typ == 0x01:
            f["raw"] = size - hdr
        out.append(f)
        o = (o + size + 7) & ~7
    return out


def walk(secs):
    for s in secs:
        yield s
        yield from walk(s.get("children", []))


def find_fvs(data):
    fvs, i = [], 0
    while (i := data.find(FV_SIG, i)) >= 0:
        base = i - 40
        if base < 0:
            i += 4
            continue
        length = int.from_bytes(data[base + 32:base + 40], "little")
        attrs = int.from_bytes(data[base + 44:base + 48], "little")
        hdrlen = int.from_bytes(data[base + 48:base + 50], "little")
        extoff = int.from_bytes(data[base + 52:base + 54], "little")
        if not (0 < length <= len(data) - base) or hdrlen < 56:
            i += 4
            continue
        fv = data[base:base + length]
        start = hdrlen
        name = None
        if extoff:
            name = g(fv[extoff:extoff + 16])
            start = extoff + int.from_bytes(fv[extoff + 16:extoff + 20], "little")
        fvs.append({"off": base, "len": length, "attrs": hex(attrs),
                    "fsguid": g(data[base + 16:base + 32]), "name": name,
                    "files": files(fv, start)})
        i = base + length
    return fvs


def show(fvs, ind=""):
    for fv in fvs:
        print(f"{ind}FV @0x{fv['off']:x} len=0x{fv['len']:x} attrs={fv['attrs']} name={fv['name']}")
        for f in fv["files"]:
            print(f"{ind}  {f['guid']} {f['type']:<10} attr={f['attr']:#04x} size={f['size']:#x} {f.get('ui','')}")
            show_secs(f.get("sections", []), ind + "      ")


def show_secs(secs, ind):
    for s in secs:
        extra = " ".join(f"{k}={s[k]}" for k in ("name", "guid", "decompressed", "version", "error", "guids") if k in s)
        print(f"{ind}{s['type']} {s['size']:#x} {extra}")
        if "fvs" in s:
            show(s["fvs"], ind + "  ")
        show_secs(s.get("children", []), ind + "  ")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    data = open(sys.argv[1], "rb").read()
    fvs = find_fvs(data)
    if "--json" in sys.argv:
        json.dump(fvs, sys.stdout, indent=1)
    else:
        show(fvs)


if __name__ == "__main__":
    main()
