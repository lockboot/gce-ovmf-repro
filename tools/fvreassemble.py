#!/usr/bin/env python3
"""Rebuild a firmware volume from the TARGET's own FFS files with our GenFv, and compare.

usage: fvreassemble.py <target.fd> <FV name e.g. DXEFV> [GenFv extra args...]

Takes the GenFv input file GenFds wrote for our build (edk2/Build/.../FV/<FV>.inf), replaces every
EFI_FILE_NAME with the target's FFS file of the same GUID (same order), runs GenFv in the build
container, and compares the result with the target's volume byte for byte. If it matches, volume
assembly (headers, pad files, alignment, checksums, XIP rebasing) is not a reproduction blocker, and
any remaining difference in that FV comes from the FFS contents. Run from research/goog-edk2 after
`make build`.
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ffscompare  # noqa: E402

FV_NAMES = {"SECFV": "763BED0D-DE9F-48F5-81F1-3E90E1B1A015", "PEIFV": "6938079B-B503-4E3D-9D24-B28337A25806",
            "DXEFV": "7CB8BDC9-F8EB-4F34-AAEA-3EE4AF6516A1", "FVMAIN_COMPACT": "48DB5E17-707C-472D-91CD-1613E7EF51B0"}
BUILD = "edk2/Build/OvmfX64/DEBUG_CLANGDWARF"


def target_fv(fd_bytes, name_guid):
    """Return the raw bytes of the FV with this name GUID (searching inside compressed sections)."""
    import lzma
    import uuid
    blobs = [fd_bytes]
    g = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
    i = 0
    while (i := fd_bytes.find(g, i)) >= 0:
        off = int.from_bytes(fd_bytes[i + 16:i + 18], "little")
        try:
            blobs.append(lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(fd_bytes[i - 4 + off:]))
        except lzma.LZMAError:
            pass
        i += 16
    want = uuid.UUID(name_guid).bytes_le
    for b in blobs:
        k = 0
        while (k := b.find(b"_FVH", k)) >= 0:
            base = k - 40
            ext = int.from_bytes(b[base + 52:base + 54], "little")
            length = int.from_bytes(b[base + 32:base + 40], "little")
            if base >= 0 and ext and b[base + ext:base + ext + 16] == want and 0 < length <= len(b) - base:
                return b[base:base + length]
            k += 4
    return None


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    fd, fvname = sys.argv[1], sys.argv[2]
    extra = sys.argv[3:]
    data = open(fd, "rb").read()
    files = ffscompare.fvs(data, {})
    name_guid = FV_NAMES[fvname]
    inf = open(f"{BUILD}/FV/{fvname}.inf").read()
    outdir = f"{BUILD}/fvreassemble/{fvname}"
    os.makedirs(outdir, exist_ok=True)
    missing = []

    def repl(m):
        path = m.group(1)
        guid = re.search(r"/([0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27})", path).group(1).upper()
        key = (name_guid, guid)
        if key not in files:
            missing.append(guid)
            return m.group(0)
        local = f"{outdir}/{guid}.ffs"
        ffs = bytearray(files[key])
        # The FFS State byte (offset 23) is stored inverted in an erase-polarity-1 FV; GenFfs writes it
        # un-inverted and GenFv inverts it, so undo the inversion for GenFv's input.
        ffs[23] ^= 0xFF
        open(local, "wb").write(bytes(ffs))
        return "EFI_FILE_NAME = " + path.split("/Build/OvmfX64/")[0] + "/Build/OvmfX64/DEBUG_CLANGDWARF/fvreassemble/" + fvname + "/" + guid + ".ffs"

    new = re.sub(r"EFI_FILE_NAME = (\S+)", repl, inf)
    if missing:
        sys.exit(f"target has no FFS for: {missing}")
    open(f"{outdir}/{fvname}.inf", "wb").write(new.encode())
    ws = new.split("/Build/OvmfX64/")[0].split("= ")[-1]
    cmd = ["make", "-s", "genfv", f"GENFV_ARGS=-i {ws}/Build/OvmfX64/DEBUG_CLANGDWARF/fvreassemble/{fvname}/{fvname}.inf "
           f"-o {ws}/Build/OvmfX64/DEBUG_CLANGDWARF/fvreassemble/{fvname}/{fvname}.Fv {' '.join(extra)}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit("GenFv failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])
    ours = open(f"{outdir}/{fvname}.Fv", "rb").read()
    tgt = target_fv(data, name_guid)
    if ours == tgt:
        print(f"{fvname}: IDENTICAL ({len(ours):#x} bytes) rebuilt from the target's FFS files")
        return
    n = sum(1 for a, b in zip(ours, tgt) if a != b) + abs(len(ours) - len(tgt))
    first = next((i for i, (a, b) in enumerate(zip(ours, tgt)) if a != b), min(len(ours), len(tgt)))
    print(f"{fvname}: DIFF {n} bytes, sizes {len(tgt):#x} (target) vs {len(ours):#x}, first at {first:#x}")


if __name__ == "__main__":
    main()
