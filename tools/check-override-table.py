#!/usr/bin/env python3
"""Guard against a duplicate per-module override block silently shadowing an earlier one.

WorkspaceCommon.py selects each module's library-order override with a long
`if/elif Module.BaseName == "X":` chain (PATCHES B16). Python evaluates the FIRST matching
branch and ignores the rest, so a second `elif Module.BaseName == "X"` block is dead code that
silently drops the real block's ops (this bit lane4 in B72: adding a second PvUefiRuntimeDxe block
shadowed B34/B80/B70 and cascaded the link order). This check fails if any BaseName appears in more
than one branch of that chain, so the shadowing can never land unnoticed.

usage: check-override-table.py [path/to/WorkspaceCommon.py]
default path: edk2/BaseTools/Source/Python/Workspace/WorkspaceCommon.py relative to CWD.
exit 0 = OK (no duplicates), exit 1 = duplicate BaseName block(s) found, exit 2 = file not found.
"""
import re
import sys

DEFAULT = "edk2/BaseTools/Source/Python/Workspace/WorkspaceCommon.py"
# Match `if Module.BaseName == "X"` and `elif Module.BaseName == "X"` (single or double quotes).
BLOCK = re.compile(r'^\s*(?:el)?if\s+Module\.BaseName\s*==\s*["\']([^"\']+)["\']')


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    try:
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError as e:
        print("check-override-table: cannot read %s: %s" % (path, e), file=sys.stderr)
        return 2

    seen = {}        # BaseName -> first 1-based line number
    dups = []        # (BaseName, first_line, dup_line)
    for i, line in enumerate(lines, 1):
        m = BLOCK.match(line)
        if not m:
            continue
        name = m.group(1)
        if name in seen:
            dups.append((name, seen[name], i))
        else:
            seen[name] = i

    if dups:
        print("check-override-table: FAIL -- duplicate override block(s) in %s:" % path,
              file=sys.stderr)
        for name, first, dup in dups:
            print("  BaseName %r: first at line %d, shadowed duplicate at line %d"
                  % (name, first, dup), file=sys.stderr)
        print("  A duplicate elif is dead code; merge its ops into the first block.",
              file=sys.stderr)
        return 1

    print("check-override-table: OK (%d module override blocks, no duplicates)" % len(seen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
