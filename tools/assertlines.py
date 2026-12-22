#!/usr/bin/env python3
"""List the (file, line, expression) of every ASSERT call site in a module, and diff two modules.

usage: assertlines.py <target.efi> <target.s> [<built.efi> <built.s>]

An edk2 ASSERT compiles to: lea FileName -> rcx; lea Description -> r8; line -> edx
(`movl $N, %edx` or `pushq $N; popq %rdx`); call DebugAssert. Line shifts between target and
built locate source edits: if every assert in a file after line L is shifted by +k, Google
inserted k lines above them.
"""
import re
import struct
import sys

INS = re.compile(r"^\s+([0-9a-f]+):\s+(\S+)\s*(.*)$")


def cstrings(pe):
    e = struct.unpack_from("<I", pe, 0x3C)[0]
    nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
    off = e + 24 + optsz
    secs = [struct.unpack_from("<8sIIII", pe, off + 40 * i) for i in range(nsec)]
    magic = struct.unpack_from("<H", pe, e + 24)[0]
    # XIP images (PEI/SEC) are rebased: objdump prints ImageBase + RVA.
    base = struct.unpack_from("<Q", pe, e + 24 + 24)[0] if magic == 0x20B else struct.unpack_from("<I", pe, e + 24 + 28)[0]

    def at(rva):
        if rva >= base > 0:
            rva -= base
        for _n, _vs, va, rs, ro in secs:
            if va <= rva < va + rs:
                s = pe[ro + rva - va:]
                return s[: s.find(b"\0")].decode(errors="replace")
        return None
    return at


def sites(efi, asm):
    at = cstrings(open(efi, "rb").read())
    lines = [INS.match(l) for l in open(asm)]
    lines = [m.groups() for m in lines if m]
    out = []
    for i, (_a, op, args) in enumerate(lines):
        if op != "leaq" or not args.endswith("%rcx") and "%rcx" not in args.split("#")[0]:
            continue
        m = re.search(r"# (0x[0-9a-f]+)", args)
        if not m or "%rcx" not in args.split("#")[0]:
            continue
        fname = at(int(m[1], 16))
        if not fname or not re.match(r"^[\w./-]+\.(c|h)$", fname.split("/")[-1]):
            continue
        desc, line = None, None
        for _a2, op2, args2 in lines[i + 1:i + 6]:
            m2 = re.search(r"# (0x[0-9a-f]+)", args2)
            if op2 == "leaq" and "%r8" in args2.split("#")[0] and m2:
                desc = at(int(m2[1], 16))
            m3 = re.match(r"\$(0x[0-9a-f]+), %edx", args2)
            if op2 == "movl" and m3:
                line = int(m3[1], 16)
            m4 = re.match(r"\$(0x[0-9a-f]+)$", args2)
            if op2 == "pushq" and m4:
                line = int(m4[1], 16)
            if op2.startswith("call") or op2 == "jmp":
                break
        if line is not None:
            out.append((fname.split("/")[-1], line, desc or "?"))
    return out


def main():
    if len(sys.argv) not in (3, 5):
        sys.exit(__doc__)
    t = sites(sys.argv[1], sys.argv[2])
    if len(sys.argv) == 3:
        for f, l, d in sorted(set(t)):
            print(f"{f}:{l}  {d}")
        return
    b = sites(sys.argv[3], sys.argv[4])
    tk = {(f, d): l for f, l, d in t}
    bk = {(f, d): l for f, l, d in b}
    for key in sorted(set(tk) | set(bk)):
        lt, lb = tk.get(key), bk.get(key)
        if lt != lb:
            delta = f"{lt - lb:+d}" if lt is not None and lb is not None else ""
            print(f"{key[0]:28} target={lt} built={lb} {delta:4}  {key[1][:70]}")


if __name__ == "__main__":
    main()
