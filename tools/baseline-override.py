#!/usr/bin/env python3
"""Baseline mode: put the target's sections into the build output of every module whose FFS does
not yet match, so that GenFds (`build ... fds`) assembles the exact target image.

usage: baseline-override.py <target.fd> <built OVMF.fd> <edk2 Build/.../X64 dir> <report.txt>

For each FFS file in the target that differs from the built image (tools/ffscompare.py), finds the
module's build output directory from the debug path inside the target's PE32
(".../X64/<module dir>/DEBUG/<Name>.dll" -> ".../X64/<module dir>/OUTPUT") and writes there, from the
target's FFS: PE32 -> <Name>.efi, PEI_DEPEX/DXE_DEPEX -> <Name>.depex, a compiled ASL table RAW section ->
<Name>.aml (when the module builds one), and for the PCD drivers the
leading RAW section -> PEIPcdDataBase.raw / DXEPcdDataBase.raw, and a VFR/UNI offset table RAW
section -> <Name>.vfruni (consumed by tools/baseline-build.py). GenFds then builds those FFS files
from Google's sections. Writes the list of overridden modules (the "still from blobs" set, i.e. the
remaining reconstruction work) to <report.txt>. Every override is a gap in the from-source goal.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ffscompare  # noqa: E402
from compare import image_base, rebase  # noqa: E402

PE32, PEI_DEPEX, DXE_DEPEX, RAW, UI = 0x10, 0x1B, 0x13, 0x19, 0x15
PCD_DB = {"PcdPeim": "PEIPcdDataBase.raw", "PcdDxe": "DXEPcdDataBase.raw"}
UNI_GUID = bytes.fromhex("e0c51389f633864d9bf143ef89fc0666")
VFR_GUID = bytes.fromhex("b47cbcd0476a5f49aa11710746da06a2")


def is_vfruni_table(b):
    return b and len(b) % 24 == 0 and all(b[i:i + 16] in (UNI_GUID, VFR_GUID) for i in range(0, len(b), 24))


def sections(ffs):
    hdr = 32 if ffs[19] & 1 else 24
    o = hdr
    while o + 4 <= len(ffs):
        size = int.from_bytes(ffs[o:o + 3], "little")
        if size < 4:
            break
        yield ffs[o + 3], ffs[o + 4:o + size]
        o = (o + size + 3) & ~3


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    tgt_fd, built_fd, x64, report = sys.argv[1:]
    tgt = ffscompare.fvs(open(tgt_fd, "rb").read(), {})
    built = ffscompare.fvs(open(built_fd, "rb").read(), {})
    lines, problems, notes = [], [], []
    for key, ffs in tgt.items():
        if built.get(key) == ffs:
            continue
        secs = list(sections(ffs))
        pe = next((b for t, b in secs if t == PE32), None)
        name = next((b.decode("utf-16-le").rstrip("\0") for t, b in secs if t == UI), None)
        if pe is None or name is None:
            # FV_IMAGE containers (FVMAIN_COMPACT's DXEFV/PEIFV wrapper) follow from their contents.
            notes.append(f"{key[1]}: not a module FFS (no PE32/UI); expected to follow from its contents")
            continue
        m = re.search(rb"DEBUG_CLANGDWARF/X64/([\x21-\x7e]+?)/DEBUG/[\x21-\x7e]+?\.dll", pe)
        if not m:
            problems.append(f"{name}: no debug path in PE32")
            continue
        out = os.path.join(x64, m.group(1).decode(), "OUTPUT")
        if not os.path.isdir(out):
            # Binary-INF modules (GooglePkg blobs) have no build dir; an XIP PEIM among them differs
            # only by GenFv's rebase, which follows from the rest of the FV. hashcheck.py has the
            # final say.
            notes.append(f"{name}: no build output dir (binary module?): {out}")
            continue
        built_pe = os.path.join(out, name + ".efi")
        bsecs = list(sections(built[key])) if key in built else []
        if (os.path.exists(built_pe) and [s for s in secs if s[0] != PE32] == [s for s in bsecs if s[0] != PE32]
                and rebase(open(built_pe, "rb").read(), image_base(pe)) == pe):
            # XIP PEIM equal to the target once relocated: it differs in the from-source FV only because
            # GenFv places it after modules of other sizes. Left as built; GenFv rebases it in place.
            notes.append(f"{name}: reproduced (differs only by XIP rebase); not overridden")
            continue
        open(built_pe, "wb").write(pe)
        wrote = ["efi"]
        dep = next((b for t, b in secs if t in (PEI_DEPEX, DXE_DEPEX)), None)
        if dep is not None:
            open(os.path.join(out, name + ".depex"), "wb").write(dep)
            wrote.append("depex")
        if name in PCD_DB:
            db = next((b for t, b in secs if t == RAW), None)
            open(os.path.join(out, PCD_DB[name]), "wb").write(db)
            wrote.append("pcddb")
        vu = next((b for t, b in secs if t == RAW and is_vfruni_table(b)), None)
        if vu is not None:
            # Read by tools/baseline-build.py in place of the offsets GenFds derives from our .map.
            open(os.path.join(out, name + ".vfruni"), "wb").write(vu)
            wrote.append("vfruni")
        aml_out = os.path.join(out, name + ".aml")
        if os.path.exists(aml_out) and name not in PCD_DB:
            # ASL module (e.g. TrEEAcpi): the target's compiled table replaces ours until the
            # reconstructed .asl compiles byte-identically; once it does, the overlay is skipped so
            # the report shows the .aml as reproduced and only the PE32 as a gap.
            aml = next((b for t, b in secs if t == RAW and not is_vfruni_table(b)), None)
            if aml is not None and open(aml_out, "rb").read() != aml:
                open(aml_out, "wb").write(aml)
                wrote.append("aml")
        lines.append(f"{name:36} {key[1]}  {m.group(1).decode()}  [{','.join(wrote)}]")
    with open(report, "w") as f:
        f.write("# Modules assembled from the target's sections in baseline mode (not yet reproduced\n")
        f.write("# from source). One line per FFS file: UI name, FFS GUID, module build dir, files written.\n")
        f.write("\n".join(sorted(lines)) + "\n")
        for n in notes:
            f.write(f"# note: {n}\n")
        for p in problems:
            f.write(f"# PROBLEM: {p}\n")
    print(f"overridden {len(lines)} modules; problems {len(problems)}")
    for n in notes:
        print("  note:", n)
    for p in problems:
        print("  PROBLEM:", p)
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
