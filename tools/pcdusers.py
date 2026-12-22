#!/usr/bin/env python3
"""Which modules read or write which dynamic PCD token, from llvm-objdump (AT&T) listings.

usage: pcdusers.py <listing.s>... [--tokens 2,3,41]

Under -Oz a PcdGet/PcdSet with a dynamic token compiles to `pushq $TOKEN; popq %rcx; callq W` (or
`movl $TOKEN, %ecx`), where W is the PcdLib wrapper: a short function that ends in an indirect
jump/call through the PCD protocol/PPI, `jmpq *OFF(%rax)`. OFF selects the member, which gives the
operation and datum type (PCD_PROTOCOL and PCD_PPI share the layout). Only calls whose callee looks
like such a wrapper are reported, which removes the noise from ordinary small-integer arguments.
Prints: token, operation, module (count).
"""
import collections
import os
import re
import sys

# PCD_PROTOCOL / PCD_PPI member offsets (MdePkg/Include/Protocol/Pcd.h, Ppi/Pcd.h).
MEMBERS = ["SetSku", "Get8", "Get16", "Get32", "Get64", "GetPtr", "GetBool", "GetSize",
           "Get8Ex", "Get16Ex", "Get32Ex", "Get64Ex", "GetPtrEx", "GetBoolEx", "GetSizeEx",
           "Set8", "Set16", "Set32", "Set64", "SetPtr", "SetBool"]
LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")
IMM = re.compile(r"^(?:pushq\s+\$(0x[0-9a-f]+)|movl\s+\$(0x[0-9a-f]+), %ecx)$")
CALL = re.compile(r"^callq\s+0x([0-9a-f]+)")
IND = re.compile(r"^(?:jmpq|callq)\s+\*(0x[0-9a-f]+)\(%r[a-z0-9]+\)")


def parse(path):
    insns = []
    for line in open(path, errors="replace"):
        m = LINE.match(line)
        if m:
            insns.append((int(m[1], 16), " ".join(m[2].split("#")[0].split())))
    return insns


def wrapper_member(insns, index, addr):
    """If the function at addr is a PcdLib wrapper, the PCD member it dispatches to."""
    i = index.get(addr)
    if i is None:
        return None
    for _, text in insns[i:i + 12]:
        m = IND.match(text)
        if m:
            off = int(m[1], 16)
            return MEMBERS[off // 8] if off % 8 == 0 and off // 8 < len(MEMBERS) else None
        if text.startswith(("retq", "int3")):
            return None
    return None


def main():
    args = sys.argv[1:]
    want = None
    if "--tokens" in args:
        k = args.index("--tokens")
        want = {int(t, 0) for t in args[k + 1].split(",")}
        args = args[:k] + args[k + 2:]
    if not args:
        sys.exit(__doc__)
    uses = collections.defaultdict(collections.Counter)
    for path in args:
        mod = os.path.splitext(os.path.basename(path))[0]
        insns = parse(path)
        index = {a: i for i, (a, _) in enumerate(insns)}
        for i, (_, text) in enumerate(insns):
            m = IMM.match(text)
            if not m:
                continue
            tok = int(m[1] or m[2], 16)
            if want is not None and tok not in want:
                continue
            for _, nxt in insns[i + 1:i + 4]:
                c = CALL.match(nxt)
                if c:
                    member = wrapper_member(insns, index, int(c[1], 16))
                    if member and "Ex" not in member and member != "SetSku":
                        uses[(tok, member)][mod] += 1
                    break
    for (tok, member), mods in sorted(uses.items()):
        print(f"{tok:3} {member:8} " + " ".join(f"{m}({n})" for m, n in sorted(mods.items())))


if __name__ == "__main__":
    main()
