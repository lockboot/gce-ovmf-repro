#!/bin/bash
# irspike.sh -- dump the regalloc inputs for one library function, for studying
# "only registers/slots differ" residuals (G82 method spike).
#
# Run INSIDE the build container (via the Makefile RUN pattern), e.g.:
#   make shell        # then: bash /repro/tools/irspike.sh <LIB> <OBJ> <FUNC>
# or one-shot:
#   docker run ... goog-edk2:build bash /repro/tools/irspike.sh <LIB> <OBJ> <FUNC>
#
#   <LIB>  path under Build/.../X64, e.g. OvmfPkg/Library/BaseMemEncryptTdxLib/BaseMemEncryptTdxLib
#   <OBJ>  object basename, e.g. MemoryEncryption
#   <FUNC> symbol to disassemble, e.g. SetMemorySharedOrPrivate
#
# Produces in /repro/out/spike/<OBJ>.<FUNC>/ :
#   <OBJ>.ll              optimized LLVM IR (post-inline): alloca order, arg vregs, first uses
#   <OBJ>.mir             MachineIR right before greedy regalloc: live-ins, CSR copies, frame objs
#   <OBJ>.dis             our codegen disassembly of <FUNC>
#   cc.txt                the exact compile command we reproduced (provenance)
#
# Why: the pinned clang snapshot makes register/stack-slot choices a deterministic
# function of the IR. If IR matches, codegen matches. So any "registers differ"
# residual means the optimized IR differs -- this dumps the IR so you can see where.
set -e
LIB=$1; OBJ=$2; FUNC=$3
[ -n "$FUNC" ] || { echo "usage: irspike.sh <LIB> <OBJ> <FUNC>"; exit 2; }

. ./edksetup.sh BaseTools >/dev/null 2>&1
MODDIR=$WORKSPACE/Build/OvmfX64/DEBUG_CLANGDWARF/X64/$LIB
cd "$MODDIR"

# Pull the exact recipe from the generated GNUmakefile (no hardcoded flags -> no drift).
# -B forces (obj is usually up to date); match the line that compiles our .c.
CMD=$(make -n -B -f GNUmakefile pbuild 2>/dev/null | grep -m1 -- "-c -o" | grep -- "$OBJ\.c")
[ -n "$CMD" ] || { echo "could not extract compile command for $OBJ"; exit 1; }

OUT=/repro/out/spike/$OBJ.$FUNC
mkdir -p "$OUT"
echo "$CMD" > "$OUT/cc.txt"

# Reproduce the obj, then derive IR / MIR by swapping the output action.
eval "$CMD"                                                              # the real .obj
OBJPATH=$(echo "$CMD" | grep -oE '[^ ]*'$OBJ'\.obj')
llvm-objdump -d --no-show-raw-insn --disassemble-symbols=$FUNC "$OBJPATH" \
  | sed -n "/<$FUNC>:/,\$p" > "$OUT/$OBJ.dis" 2>&1 || true

# -emit-llvm -S  (replace "-c" with emit, redirect -o)
LL=$(echo "$CMD" | sed -e 's/ -c / -emit-llvm -S /' -e "s# -o [^ ]*$OBJ\.obj# -o $OUT/$OBJ.ll#")
eval "$LL"

# pre-greedy MIR (one dump per function; grep out the target afterwards)
MIR=$(echo "$CMD" | sed -e 's/ -c / -S /' -e "s# -o [^ ]*$OBJ\.obj# -o /dev/null#")
eval "$MIR -mllvm -print-before=greedy" > "$OUT/$OBJ.mir" 2>&1 || true

echo "wrote $OUT :"; ls -la "$OUT"
echo "--- $FUNC prologue ---"; sed -n "/<$FUNC>:/,/subq/p" "$OUT/$OBJ.dis"
echo "--- insn count ---"; grep -cE '^\s+[0-9a-f]+:' "$OUT/$OBJ.dis"
