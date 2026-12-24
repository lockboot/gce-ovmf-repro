#!/usr/bin/env python3
"""FD-level diff report: map every differing region of the from-source OVMF.fd to FV, FFS file,
section and module, and give one headline.

usage: fddiff.py <target.fd> <built.fd> [--headline] [--rebased]

Works at the decompressed FFS level (tools/ffscompare.fvs descends into the LZMA-compressed
FVMAIN_COMPACT), because a single inner-module change makes the whole compressed blob differ, so a
raw whole-file byte count is not actionable. The whole-file SHA-256 is still reported as the
hash verdict.

Each differing FFS file is classed:
  DIFF      raw bytes differ (real reconstruction gap); reports the first differing section, and for
            a PE32/TE section the PE section name of the first differing byte.
  REBASED   the module is byte-reproduced: its PE equals the target once relocated to the target's
            ImageBase, and its non-PE sections are equal. The only difference in the .fd is the XIP
            load address GenFv assigned, which follows from the sizes of everything before it in the
            FV. These vanish automatically once the DIFF modules above them are byte-exact. The
            report prints built-vs-target ImageBase so you can see the placement delta.
  CONTAINER an FFS with no module (no PE32/TE+UI): the compressed FVMAIN_COMPACT wrapper around the
            DXE/PEI FV. Its bytes are the LZMA re-expression of the inner FFS files listed below it,
            so they are NOT counted in the headline (that would double-count the inner modules);
            it becomes identical once its contents do.
  MISSING   present in the target, absent from the build.
  EXTRA     present in the build, absent from the target.

Headline: "from-source .fd: N differing bytes in M files; hash match yes/no"
With --headline, print only that line (cheap enough for `make metrics`).
"""
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ffscompare  # noqa: E402
from compare import image_base, rebase, sections as pe_sections, where  # noqa: E402

PE32, TE, DXE_DEPEX, UI, PEI_DEPEX, RAW = 0x10, 0x12, 0x13, 0x15, 0x1B, 0x19
SEC_NAME = {0x10: "PE32", 0x12: "TE", 0x13: "DXE_DEPEX", 0x14: "VERSION", 0x15: "UI",
            0x17: "FV_IMAGE", 0x18: "FREEFORM_GUID", 0x19: "RAW", 0x1B: "PEI_DEPEX",
            0x1C: "SMM_DEPEX", 0x02: "GUID_DEFINED", 0x01: "COMPRESSION"}


def ffs_sections(ffs):
    """[(type, body_off_in_ffs, body)] for each leaf section of an FFS file."""
    hdr = 32 if ffs[19] & 1 else 24  # FFS_ATTRIB_LARGE_FILE
    o = hdr
    out = []
    while o + 4 <= len(ffs):
        size = int.from_bytes(ffs[o:o + 3], "little")
        if size == 0xFFFFFF:
            size = int.from_bytes(ffs[o + 4:o + 8], "little")
            body = o + 8
        else:
            body = o + 4
        if size < 4:
            break
        out.append((ffs[o + 3], body, ffs[body:o + size]))
        o = (o + size + 3) & ~3
    return out


def pe_of(ffs):
    for t, _off, b in ffs_sections(ffs):
        if t in (PE32, TE):
            return b
    return None


def byte_diff(a, b):
    return sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))


def classify(tgt_ffs, blt_ffs):
    """Return (class, detail). Mirrors tools/baseline-override.py's REBASED/container tests."""
    t_secs = ffs_sections(tgt_ffs)
    b_secs = ffs_sections(blt_ffs)
    t_pe, b_pe = pe_of(tgt_ffs), pe_of(blt_ffs)
    # No module PE => the FVMAIN_COMPACT container; its bytes follow from the inner FFS files.
    if t_pe is None:
        t = t_secs[0][0] if t_secs else None
        return "CONTAINER", f"{SEC_NAME.get(t, '?')} (size {len(tgt_ffs):#x} vs {len(blt_ffs):#x})"
    # Non-PE sections equal and PE equal once relocated to the target's base => placement-only.
    t_rest = [(t, b) for t, _o, b in t_secs if t not in (PE32, TE)]
    b_rest = [(t, b) for t, _o, b in b_secs if t not in (PE32, TE)]
    if t_pe is not None and b_pe is not None and t_rest == b_rest:
        reb = rebase(b_pe, image_base(t_pe))
        if reb is not None and reb == t_pe:
            return "REBASED", (image_base(b_pe), image_base(t_pe))
    # DIFF: locate first differing section and (for PE) the PE section of the first byte.
    for i, (t, _o, tb) in enumerate(t_secs):
        bb = b_secs[i][2] if i < len(b_secs) else b""
        if tb != bb:
            sname = SEC_NAME.get(t, f"0x{t:02x}")
            if t in (PE32, TE) and tb and bb:
                off = next((k for k in range(min(len(tb), len(bb))) if tb[k] != bb[k]),
                           min(len(tb), len(bb)))
                return "DIFF", f"{sname} @PE:{where(tb, off)} first@0x{off:x}"
            return "DIFF", f"{sname} (size {len(tb):#x} vs {len(bb):#x})"
    return "DIFF", f"section set differs ({len(t_secs)} vs {len(b_secs)})"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = {a for a in sys.argv[1:] if a.startswith("--")}
    if len(args) != 2:
        sys.exit(__doc__)
    t_raw, b_raw = open(args[0], "rb").read(), open(args[1], "rb").read()
    hash_ok = hashlib.sha256(t_raw).digest() == hashlib.sha256(b_raw).digest()
    a, b = ffscompare.fvs(t_raw, {}), ffscompare.fvs(b_raw, {})

    rows, total_bytes, nfiles = [], 0, 0
    for key in a:
        fv, guid = key
        name = ffscompare.ui(a[key]) or guid
        if key not in b:
            rows.append((10**12, "MISSING", name, fv, guid, 0, ""))
            nfiles += 1
            continue
        if a[key] == b[key]:
            continue
        nb = byte_diff(a[key], b[key])
        try:
            cls, detail = classify(a[key], b[key])
        except Exception as e:  # never let a malformed FFS crash the report
            cls, detail = "DIFF", f"(parse error: {e})"
        if cls == "REBASED":
            bbase, tbase = detail
            detail = f"ImageBase built {bbase:#x} vs target {tbase:#x} (delta {bbase - tbase:+#x})"
        if cls != "CONTAINER":  # containers double-count their inner FFS; exclude from totals
            nfiles += 1
            total_bytes += nb
        rows.append((nb, cls, name, fv, guid, nb, detail))
    extras = [(ffscompare.ui(b[key]) or key[1], key[0]) for key in b if key not in a]

    diff_n = sum(1 for r in rows if r[1] == "DIFF")
    reb_n = sum(1 for r in rows if r[1] == "REBASED")
    miss_n = sum(1 for r in rows if r[1] == "MISSING")
    cont_n = sum(1 for r in rows if r[1] == "CONTAINER")
    diff_bytes = sum(r[5] for r in rows if r[1] == "DIFF")

    cont = f", +{cont_n} compressed FV container" if cont_n else ""
    headline = (f"from-source .fd: {total_bytes} differing bytes in {nfiles} files "
                f"(DIFF {diff_n}/{diff_bytes}B, REBASED {reb_n}, MISSING {miss_n}{cont}); "
                f"hash match {'yes' if hash_ok else 'no'}")
    if "--headline" in opts:
        print(headline)
        return

    print(headline)
    print(f"  target sha256 {hashlib.sha256(t_raw).hexdigest()}")
    print(f"  built  sha256 {hashlib.sha256(b_raw).hexdigest()}")
    print()
    want = None
    if "--rebased" in opts:
        want = "REBASED"
    for nb, cls, name, fv, guid, b_, detail in sorted(rows, reverse=True):
        if want and cls != want:
            continue
        loc = fv if fv.startswith("@") else fv[:8]
        print(f"  {cls:8} {name:36} {b_:>7}B  {loc}  {guid}  {detail}")
    for name, fv in extras:
        print(f"  {'EXTRA':8} {name:36} {'':>7}   {fv[:8] if not fv.startswith('@') else fv}")
    print()
    print("REBASED files are byte-reproduced modules whose only .fd difference is the GenFv load "
          "address;\nthey become identical once the DIFF files before them in their FV reach the "
          "target sizes.")


if __name__ == "__main__":
    main()
