#!/usr/bin/env bash
# Show the compiler/linker error behind a quiet `build -q` failure.
#
# usage: tools/builderr.sh <build log> [image]
#
# Finds the module directory of the first "make tbuild [<dir>]" failure in the log and re-runs
# make there inside the build container, printing the error lines. Run from research/goog-edk2.
set -euo pipefail
log=$1
image=${2:-goog-edk2:build}
dir=$(grep -m1 -o 'make tbuild \[[^]]*\]' "$log" | sed 's/^make tbuild \[//; s/\]$//')
[ -n "$dir" ] || { echo "no 'make tbuild' failure in $log" >&2; exit 1; }
ws=${dir%%/Build/*}
snap=$(sed -n 's/^SNAP *?= *//p' Makefile)
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD/edk2:$ws" -w "$ws" \
	--mount "type=bind,src=$PWD/toolchains/$snap,dst=/opt/clang,readonly" \
	-e WORKSPACE="$ws" -e CLANG_BIN=/opt/clang/bin/ -e HOME=/tmp \
	-e NASM_PREFIX=/opt/nasm/bin/ -e IASL_PREFIX=/opt/iasl/bin/ "$image" \
	bash -c ". ./edksetup.sh BaseTools >/dev/null && make -s -C '$dir' -f GNUmakefile tbuild 2>&1 | grep -E -A2 'error|undefined' | head -30"
