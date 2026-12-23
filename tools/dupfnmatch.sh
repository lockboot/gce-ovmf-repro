#!/bin/bash
# fnmatch for a module with several FFS copies (CpuMpPei, CpuDxe): compares one copy, by FILE_GUID.
# usage: tools/dupfnmatch.sh <Module> <guid-lowercase> [<build-subdir, default: the guid or Module>]
# Writes $OUT/diff/<Module>_<guid>.{tgt.s,built.s,fn}; prints the summary line.
set -eu
M=$1; G=$2; SUB=${3:-}
SNAP=${SNAP:-clang-llvmorg-24-init-211-g4584a648-1}; OUT=out/$SNAP; D=$OUT/diff
mkdir -p $D/tgt
python3 -I tools/extract-guid.py images/gce-ovmf-tdx-624ac419.fd $D/tgt $M >/dev/null
B=$(ls $OUT/${M}_*.efi | grep -i "_$G.efi")
[ -n "$SUB" ] || { [ -d edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64/UefiCpuPkg/$M/$G ] && SUB=$G || SUB=$M; }
MAP=$(find edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64 -path "*/$M/$SUB/DEBUG/$M.map" | head -1)
docker run --rm -u $(id -u):$(id -g) -v $PWD/$OUT:/o goog-edk2:build bash -c "\
  llvm-objdump -d --no-show-raw-insn /o/diff/tgt/${M}_$G.efi > /o/diff/${M}_$G.tgt.s && \
  llvm-objdump -d --no-show-raw-insn /o/$(basename $B) > /o/diff/${M}_$G.built.s"
python3 -I tools/funcmatch.py $D/${M}_$G.tgt.s $D/${M}_$G.built.s $MAP > $D/${M}_$G.fn
tail -1 $D/${M}_$G.fn
