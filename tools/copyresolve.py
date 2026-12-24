#!/usr/bin/env python3
# Resolve the per-copy artifact paths the asmdiff/fnmatch flow needs for a module that may be
# one of several same-UI-named FFS copies (e.g. the GCE image's two CpuMpPei / CpuDxe).
#
#   python3 -I copyresolve.py <OUT> <BUILDROOT> <MOD>
#
# MOD is either a plain base name (CpuMpPei) or the compare.py duplicate form <base>@<hex8>
# (CpuMpPei@EDADEB9D, hex8 = first 8 hex of the FFS GUID). Prints shell-eval-able assignments:
#   BUILTEFI  basename (no .efi) of the built artifact in OUT to disassemble
#   TGTNAME   basename to extract the target copy as (matches BUILTEFI)
#   MAP       path to the matching per-copy linker .map
#   EXTRACT   guid|plain -- which extractor the Makefile should use
# For a plain module these reduce to the module's own name and $(OUT)/<name>.map (unchanged
# behaviour). For a copy, BUILTEFI/TGTNAME is <base>_<FULLGUID> (the build artifact basename)
# and MAP is the FV/Ffs/<FULLGUID><base>/<FULLGUID>.map (the final linked map, symbol->section
# correct for funcmatch).
import sys, os, glob

OUT, BUILDROOT, MOD = sys.argv[1], sys.argv[2], sys.argv[3]

if "@" not in MOD:
    base = MOD
    print(f"BUILTEFI={base}")
    print(f"TGTNAME={base}")
    print(f"MAP={OUT}/{base}.map")
    print("EXTRACT=plain")
    sys.exit(0)

base, hex8 = MOD.split("@", 1)
hex8 = hex8.lower()

# built artifact in OUT: <base>_<FULLGUID>.efi
cands = [os.path.basename(p)[:-4] for p in glob.glob(f"{OUT}/{base}_*.efi")
         if os.path.basename(p)[len(base) + 1:len(base) + 1 + len(hex8)].lower() == hex8]
if not cands:
    sys.stderr.write(f"copyresolve: no built {base}_{hex8}*.efi in {OUT}\n")
    sys.exit(1)
builtefi = cands[0]
fullguid = builtefi[len(base) + 1:]  # <FULLGUID>

# per-copy linked map: FV/Ffs/<FULLGUID><base>/<FULLGUID>.map
mapglob = glob.glob(f"{BUILDROOT}/FV/Ffs/{fullguid}*/{fullguid}*.map")
if not mapglob:
    # fall back to any FV/Ffs dir whose name starts with the hex8 and ends with the base
    mapglob = [p for p in glob.glob(f"{BUILDROOT}/FV/Ffs/*{base}/*.map")
               if os.path.basename(os.path.dirname(p)).lower().startswith(hex8)]
if not mapglob:
    sys.stderr.write(f"copyresolve: no FV/Ffs map for {base}_{fullguid}\n")
    sys.exit(1)

print(f"BUILTEFI={builtefi}")
print(f"TGTNAME={builtefi}")
print(f"MAP={mapglob[0]}")
print("EXTRACT=guid")
