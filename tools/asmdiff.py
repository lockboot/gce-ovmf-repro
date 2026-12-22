#!/usr/bin/env python3
"""Diff two llvm-objdump -d listings with addresses and branch/RIP targets normalized away.

usage: asmdiff.py <target.s> <built.s> [context]

Lines are reduced to mnemonic + operands with absolute addresses replaced by '@', so code
that is identical but shifted compares equal. Prints a unified diff (default 3 lines of context)
with the target address kept as a comment on each line for navigation.
"""
import difflib
import re
import sys

LINE = re.compile(r"^\s*([0-9a-f]+):\s+(.*)$")


def norm(path):
    out = []
    for raw in open(path):
        m = LINE.match(raw)
        if not m:
            continue
        addr, ins = m.groups()
        ins = re.sub(r"\s+#.*$", "", ins)            # drop '# 0x... <sym>' comments
        ins = re.sub(r"<[^>]*>", "", ins)
        ins = re.sub(r"^(j\w+|callq|call|jmp|jmpq|loop\w*)\s+0x[0-9a-f]+", r"\1 @", ins)
        ins = re.sub(r"-?0x[0-9a-f]+\(%rip\)", "@(%rip)", ins)
        ins = re.sub(r"\s+", " ", ins).strip()
        out.append((ins, addr))
    return out


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    a, b = norm(sys.argv[1]), norm(sys.argv[2])
    ctx = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    sm = difflib.SequenceMatcher(None, [x for x, _ in a], [x for x, _ in b], autojunk=False)
    same = sum(bl.size for bl in sm.get_matching_blocks())
    print(f"# target {len(a)} insns, built {len(b)} insns, matching {same}")
    for group in sm.get_grouped_opcodes(ctx):
        print("@@")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for x, ad in a[i1:i2]:
                    print(f"  {x:60} ; {ad}")
                continue
            for x, ad in a[i1:i2]:
                print(f"- {x:60} ; t:{ad}")
            for x, ad in b[j1:j2]:
                print(f"+ {x:60} ; b:{ad}")


if __name__ == "__main__":
    main()
