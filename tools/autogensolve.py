#!/usr/bin/env python3
"""Cross-module solve for AutoGen.c line shifts (input: tools/autogenshift.py --json output).

usage: python3 -I tools/autogensolve.py [out/autogenshift/all.json] [--model current|snp] [--who TOKEN ...]

For every measured module, parses the built DEBUG/AutoGen.c into declarations and their line cost
(GUID/protocol/PPI 1, library-declared FixedAtBuild PCD 9, library-declared dynamic PCD 6, module
FixedAtBuild PCD 1, module dynamic PCD 0) and takes the linked library instances from the JSON.

--model current   residual = measured shift (target line - built line).
--model snp       residual after the notes/slop/autogen-shift.md hypothesis: Google's 18 lines in every
                  MemEncryptSevLib/CcExitLib/AmdSvsmLib user are AmdSvsmLib's [Pcd]
                  PcdOvmfSnpSecretsBase/Size (not the G12 PvUefiSharedMem pair in the SEV INFs),
                  the real AmdSvsmLib is linked everywhere (no Null), PvUefiLib consumers declare the
                  PvUefiSharedMem pair through PvUefiLib only and PvUefiLib's calibration is 18 lines
                  smaller (29 -> 11). The residual is the shift that build would still show.

Groups modules by residual and prints, per group, the declarations/libraries present in all its
modules and in no zero-residual module (declarations Google has and we lack are invisible here: a
positive residual only says where, i.e. which libraries, to look). --who TOKEN lists the modules
whose AutoGen.c declares TOKEN, with their residuals.
"""
import collections
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNP = ("PcdOvmfSnpSecretsBase", "PcdOvmfSnpSecretsSize")
PVU = ("PcdOvmfPvUefiSharedMemBase", "PcdOvmfPvUefiSharedMemSize")
SEV = {"SecMemEncryptSevLib", "PeiMemEncryptSevLib", "DxeMemEncryptSevLib"}


def decls(path):
    """{(kind, name)}: guid, pcd-mod-FixedAtBuild/BinaryPatch, pcd-lib-fixed/patch/dyn."""
    lines = open(path, errors="replace").read().split("\n")
    out, sect, i = set(), "", 0
    while i < len(lines):
        s = lines[i]
        if s.startswith("// Definition of PCDs used in this module"):
            sect = "mod"
        elif s.startswith("// Definition of PCDs used in libraries"):
            sect = "lib"
        m = re.match(r"^GLOBAL_REMOVE_IF_UNREFERENCED\s+EFI_GUID\s+(\w+)", s)
        if m:
            out.add(("guid", m[1]))
        m = re.match(r"^(?:GLOBAL_REMOVE_IF_UNREFERENCED (?:const )?|volatile\s+)\w+ _gPcd_(FixedAtBuild|BinaryPatch)_(?!Size_)(\w+)", s)
        if m and sect == "mod":
            out.add(("pcd-mod-" + m[1], m[2]))
        m = re.match(r"^#define _PCD_TOKEN_(\w+)\s", s)
        if m and sect == "lib":
            j = i + 1
            while j < len(lines) and lines[j].strip():
                j += 1
            body = "\n".join(lines[i:j])
            k = "fixed" if "_gPcd_FixedAtBuild_" in body else "patch" if "BinaryPatch" in body else "dyn"
            out.add(("pcd-lib-" + k, m[1]))
            i = j
            continue
        i += 1
    return out


def snp_model(name, libs, d):
    """Predicted (Google - ours) lines under the 'snp' hypothesis."""
    lib = set(libs)
    svsm = bool({"AmdSvsmLib", "AmdSvsmLibNull"} & lib) or bool(SEV & lib)
    pvlib = bool({"PvUefiLib", "PvUefiCryptLib"} & lib)
    pv = pvlib or name.startswith("PvUefiRuntimeDxe")
    google = (set(SNP) if svsm else set()) | (set(PVU) if pv else set())
    pred = 0
    for n in SNP + PVU:
        if any(k.startswith("pcd-mod") and x == n for k, x in d):
            continue  # module-declared: same 1/0 line on both sides
        pred += 9 * ((n in google) - (("pcd-lib-fixed", n) in d))
    if pvlib:
        pred -= 18
    return pred, svsm or pv


def main():
    args = sys.argv[1:]
    src = args.pop(0) if args and args[0].endswith(".json") else os.path.join(ROOT, "out/autogenshift/all.json")
    model = "current"
    who = []
    while args:
        a = args.pop(0)
        if a == "--model":
            model = args.pop(0)
        elif a == "--who":
            who += args
            args = []
        else:
            sys.exit(__doc__)
    res, items = {}, {}
    for j in json.load(open(src)):
        if not j.get("autogen") or j.get("first_shift") is None:
            continue
        d = decls(os.path.join(ROOT, j["autogen"]))
        r = j["first_shift"]
        if model == "snp":
            pred, touched = snp_model(j["module"], j.get("libs", []), d)
            if touched:
                r -= pred
        res[j["module"]] = r
        items[j["module"]] = d | {("lib", x) for x in j.get("libs", [])}
    if who:
        for t in who:
            ms = sorted((res[m], m) for m in items if any(x == t for _k, x in items[m]))
            print(t, " ".join(f"{m}:{r:+d}" for r, m in ms))
        return
    groups = collections.defaultdict(list)
    for m, r in res.items():
        groups[r].append(m)
    zero = set().union(*(items[m] for m in groups.get(0, [])))
    print(f"model {model}: {len(groups.get(0, []))}/{len(res)} modules at 0")
    for r in sorted(groups):
        if r == 0:
            continue
        common = sorted(set.intersection(*(items[m] for m in groups[r])) - zero)
        print(f"{r:+5d}  {' '.join(groups[r])}")
        libs = [x for k, x in common if k == "lib"]
        dec = [f"{k}:{x}" for k, x in common if k != "lib"]
        if libs:
            print(f"       libraries only here: {' '.join(libs)}")
        if dec:
            print(f"       declarations only here ({len(dec)}): {' '.join(dec[:12])}{' ...' if len(dec) > 12 else ''}")


if __name__ == "__main__":
    main()
