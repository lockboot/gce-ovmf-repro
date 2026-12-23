#!/usr/bin/env python3
"""Re-run BaseTools' library ordering for one module offline, to test library-set hypotheses.

usage: liborder.py <edk2 dir> <module build dir> [--edge|--drop Lib:Class]... [--ctor|--noctor Lib]

<module build dir> is Build/.../X64/<path>/<Module> (its GNUmakefile lists the resolved library
instances). Re-implements WorkspaceCommon.GetModuleLibInstances: discovery by popping a consumer
stack and walking each INF's [LibraryClasses] in order, ConsumedBy edges, the constructor-aware
topological sort, then reverse. Prints the resulting library order (the link order and the
constructor call order). Hypotheses: --edge Lib:Class adds class Class to library Lib's
[LibraryClasses] (appended), --drop Lib:Class removes one; --ctor/--noctor force whether Lib has a constructor. Lib is the
instance BASE_NAME. --classes A,B,C replaces the module INF's [LibraryClasses] order. --add-inf <path>
adds a library instance from an INF that the module does not resolve today (e.g. a reconstructed
GCE library), so a hypothesis can pull it in with --edge.
"""
import os
import re
import sys
from collections import OrderedDict

ARCH = "X64"


def parse_inf(path):
    defines, classes, section = {}, [], ""
    for raw in open(path, errors="replace"):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            section = line.strip("[]").replace(" ", "")
            continue
        names = [s.split(".") for s in section.split(",")]
        if any(n[0].lower() == "defines" for n in names):
            if "=" in line:
                k, v = [x.strip() for x in line.split("=", 1)]
                defines.setdefault(k, []).append(v)
        elif any(n[0].lower() == "libraryclasses" and (len(n) == 1 or n[1].upper() in (ARCH, "COMMON"))
                 for n in names):
            classes.append(line.split("|")[0].strip())
    return defines, classes


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        sys.exit(__doc__)
    edk2, mdir = args[0], args[1]
    extra, force, drop = {}, {}, {}
    override = None
    added = []
    k = 2
    while k < len(args):
        if args[k] == '--discovery':
            k += 1
            continue
        if args[k] == "--edge":
            lib, cls = args[k + 1].split(":")
            extra.setdefault(lib, []).append(cls)
        elif args[k] == "--drop":
            lib, cls = args[k + 1].split(":")
            drop.setdefault(lib, []).append(cls)
        elif args[k] == "--add-inf":
            added.append(args[k + 1])
        elif args[k] == "--classes":
            override = args[k + 1].split(",")
        elif args[k] in ("--ctor", "--noctor"):
            force[args[k + 1]] = args[k] == "--ctor"
        k += 2
    mk = open(os.path.join(mdir, "GNUmakefile")).read()
    module_file = re.search(r"^MODULE_FILE\s*=\s*(\S+)", mk, re.M)[1]
    rel = os.path.dirname(os.path.normpath(mdir)).split(os.sep + ARCH + os.sep, 1)[1]
    module_inf = os.path.join(edk2, rel, module_file)
    libs = re.findall(r"\$\(BIN_DIR\)/(\S+)/OUTPUT/\S+\.lib", mk)
    inst, info = {}, {}
    for rel in libs + added:
        if rel in added:
            inf = rel
        else:
            d = os.path.join(edk2, os.path.dirname(rel))
            base = os.path.basename(rel)
            inf = os.path.join(d, base + ".inf")
        if not os.path.exists(inf):
            cands = [f for f in os.listdir(d) if f.endswith(".inf")]
            inf = next((os.path.join(d, f) for f in cands
                        if re.search(r"BASE_NAME\s*=\s*" + re.escape(base) + r"\b", open(os.path.join(d, f), errors="replace").read())), None)
        defines, classes = parse_inf(inf)
        name = defines["BASE_NAME"][0]
        lc = defines.get("LIBRARY_CLASS", [""])[0].split("|")[0].strip()
        info[name] = {"classes": [c for c in classes if c not in drop.get(name, [])] + extra.get(name, []),
                      "ctor": force.get(name, "CONSTRUCTOR" in defines)}
        if rel in added:
            inst[lc] = name
        else:
            inst.setdefault(lc, name)
    _, mclasses = parse_inf(module_inf)
    if override:
        mclasses = override
    # discovery (stack), as BaseTools
    stack = [("<module>", mclasses)]
    found = OrderedDict()
    consumed = {}
    ctor = []
    while stack:
        m, classes = stack.pop()
        for c in classes:
            lib = inst.get(c)
            if lib is None:
                continue
            if lib not in found.values() and c not in found:
                found[c] = lib
                stack.append((lib, info[lib]["classes"]))
            if info[lib]["ctor"] and lib not in ctor:
                ctor.append(lib)
            if m != "<module>":
                consumed.setdefault(lib, [])
                if m not in consumed[lib]:
                    consumed[lib].append(m)
    order_list = list(OrderedDict.fromkeys(found.values()))
    if '--discovery' in sys.argv:
        for c, l in found.items():
            print(f'{c} : {l}')
        return
    for l in order_list:
        consumed.setdefault(l, [])
    q = [l for l in order_list if not consumed[l]]
    out = []
    while True:
        removed = True
        while not q and removed:
            removed = False
            for item in order_list:
                if item not in ctor:
                    continue
                for node in consumed[item]:  # live list, as BaseTools (removal skips the next)
                    if node in ctor:
                        continue
                    consumed[item].remove(node)
                    removed = True
                    if not consumed[item]:
                        q.insert(0, item)
                        break
                if q:
                    break
        if not q:
            break
        node = q.pop()
        out.append(node)
        for item in order_list:
            if node in consumed[item]:
                consumed[item].remove(node)
                if not consumed[item]:
                    q.insert(0, item)
    for item in order_list:
        if item not in out:
            out.append(item)
    out.reverse()
    for l in out:
        print(f"{l}{'  (ctor)' if l in ctor else ''}")


if __name__ == "__main__":
    main()
