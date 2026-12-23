#!/bin/bash
# Rebuild and diff QemuFwCfgAcpiPlatform functions against the GCE image (G19 rev work).
# usage: tools/fwcfg-iter.sh [Func tgt_start tgt_end]...   (run from the workspace root)
set -e
O=out/clang-llvmorg-24-init-211-g4584a648-1
T=out/gapaudit/tgt/QemuFwCfgAcpiPlatform.efi
make -s build > out/fwcfg-build.log 2>&1 || { grep -n 'error' out/fwcfg-build.log | head -20; exit 1; }
M=$O/QemuFwCfgAcpiPlatform.map
while [ $# -ge 3 ]; do
  f=$1; ts=$2; te=$3; shift 3
  read a sz < <(grep -w "$f" $M | awk 'NF==5{print $1,$3; exit}')
  be=$(printf '%x' $((0x$a + 0x$sz)))
  echo "== $f t:$ts-$te b:$a-$be"
  tools/fndiff.sh $T $O/QemuFwCfgAcpiPlatform.efi $ts $te $a $be > out/fwcfg-$f.diff 2>&1 || true
  head -1 out/fwcfg-$f.diff; grep -c '^[<>]' out/fwcfg-$f.diff || true
done
read a sz < <(grep -w InstallQemuFwCfgTables $M | awk 'NF==5{print $1,$3; exit}')
python3 -I tools/shapediff.py $T $O/QemuFwCfgAcpiPlatform.efi 6883 8994 $a $(printf '%x' $((0x$a + 0x$sz))) > out/fwcfg-shape.txt
head -1 out/fwcfg-shape.txt
