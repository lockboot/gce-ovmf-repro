#!/usr/bin/env python3
# Extract a target module from the .fd disambiguated by its FFS file GUID, so the two
# same-UI-named copies (e.g. the GCE image's two CpuDxe/CpuMpPei) can be told apart.
# The main tools/extract-modules.py names by the UI section and overwrites duplicates;
# the build names artifacts <UIName>_<ModuleGuid>.efi. This writes <OUTDIR>/<name>.efi
# where <name> matches the build artifact's basename you pass in (UIName_GUID).
#
#   python3 -I extract-module-guid.py <image.fd> <outdir> <UIName_GUID> [<UIName_GUID> ...]
#
# Matches when the UI name is a prefix of <UIName_GUID> and the FFS GUID equals the
# suffix. Falls back to printing all copies if no arg matches.
import sys, os, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
# reuse the fvscan loader + the files()/secs() helpers from extract-modules.py
exec(open(os.path.join(HERE, 'extract-modules.py')).read().split("if __name__")[0])

def copies(path):
    b = load(path)
    for o, s, t in files(b):
        d = b[o:o + s]
        n = pe = None
        for k, c in secs(d):
            if k == 0x15:
                n = c.decode('utf-16-le').rstrip('\0')
            if k in (0x10, 0x12):
                pe = c
        if n and pe:
            g = str(uuid.UUID(bytes_le=b[o:o + 16])).upper()
            yield n, g, pe

if __name__ == '__main__':
    image, outdir = sys.argv[1], sys.argv[2]
    wants = [w.upper() for w in sys.argv[3:]]
    orig = {w.upper(): w for w in sys.argv[3:]}  # preserve the caller's exact casing
    allc = list(copies(sys.argv[1]))
    hit = False
    for n, g, pe in allc:
        key = f'{n}_{g}'.upper()
        if key in wants:
            name = orig[key]  # exact basename the build uses (matches the Makefile)
            open(f'{outdir}/{name}.efi', 'wb').write(pe)
            print('wrote', f'{name}.efi', len(pe))
            hit = True
    if not hit:
        for n, g, pe in allc:
            print('copy', n, g, len(pe))
