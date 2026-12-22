#!/bin/bash
# Per-function normalized disassembly diff: target module vs our built module.
#
# When reconstructing a GCE module from source, `make asmdiff MOD=X` gives a whole-module diff that
# is noisy (function-order + layout differences cascade). This tool diffs ONE function at a time,
# masking layout-dependent operands (rip-relative displacements, branch/call targets), so what's left
# is the real logic / register-allocation / instruction-selection difference for that function.
#
# Usage:
#   tools/fndiff.sh <target.efi> <built.efi> <tgt_start> <tgt_end> <built_start> <built_end>
#
#   <target.efi>   the extracted target module, e.g. out/<snap>/diff/tgt/X.efi  (from `make asmdiff`)
#   <built.efi>    our build,                   e.g. out/<snap>/X.efi
#   addresses      hex (no 0x), the function's [start,end) in each image.
#                  Target function addresses: from the Binary Ninja HLIL (tools/hlil.py funcs) or a
#                  disassembler. Built function addresses+sizes: from the linker .map, e.g.
#                    grep -iw <FuncName> out/<snap>/X.map | awk 'NF==5{print $1,$3}'   # vma size
#                  end = start + size.
#
# Prints "LOGICALLY IDENTICAL (masked)" when only layout operands differ -- i.e. the function body is
# byte-identical modulo relocation/placement, so it will match once the whole module lays out the same.
set -u
norm() {
  llvm-objdump -d --no-show-raw-insn --start-address=0x$2 --stop-address=0x$3 "$1" 2>/dev/null \
    | grep -E '^ +[0-9a-f]+:' \
    | sed -E -e 's/^ +[0-9a-f]+:\t//' \
             -e 's/ +#.*//' \
             -e 's/(call|j[a-z]+) +0x[0-9a-f]+/\1 @/' \
             -e 's/-?0x[0-9a-f]+\(%rip\)/@(%rip)/g' \
             -e 's/ +$//'
}
# Fall back to GNU objdump if llvm-objdump is unavailable (results are self-consistent either way,
# since both sides use the same tool; llvm-objdump matches the image's own toolchain).
command -v llvm-objdump >/dev/null || norm() {
  objdump -d --no-show-raw-insn --start-address=0x$2 --stop-address=0x$3 "$1" 2>/dev/null \
    | grep -E '^ +[0-9a-f]+:' \
    | sed -E -e 's/^ +[0-9a-f]+:\t//' -e 's/ +#.*//' \
             -e 's/(call|j[a-z]+) +0x[0-9a-f]+/\1 @/' -e 's/-?0x[0-9a-f]+\(%rip\)/@(%rip)/g' -e 's/ +$//'
}
tgt=$1; blt=$2; ts=$3; te=$4; bs=$5; be=$6
norm "$tgt" "$ts" "$te" > /tmp/fndiff.t.s
norm "$blt" "$bs" "$be" > /tmp/fndiff.b.s
echo "### target $(wc -l </tmp/fndiff.t.s) insns, built $(wc -l </tmp/fndiff.b.s) insns"
if diff /tmp/fndiff.t.s /tmp/fndiff.b.s; then echo "   >>> LOGICALLY IDENTICAL (masked) <<<"; fi
