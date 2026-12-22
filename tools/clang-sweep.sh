#!/bin/sh
# Build one module with each given compiler and report per-function matches against the target.
#
# usage: tools/clang-sweep.sh <MOD> <MODULE.inf> <compiler>...
#   compiler = a distro major ("17") or a Chromium snapshot name ("clang-llvmorg-19-init-8091-gab037c4f-1")
#
# Prints one line per compiler: exact-function count and the names of the functions that differ.
# Run from research/goog-edk2. Snapshots are fetched into toolchains/ on first use.
set -eu
mod=$1; inf=$2; shift 2
for c in "$@"; do
    case $c in
        [0-9]*) sel="CLANG_VER=$c"; out=out/clang$c ;;
        *)      sel="SNAP=$c"; out=out/$c; make -s fetch-clang SNAP=$c >/dev/null ;;
    esac
    if ! make build $sel MODULE=$inf > "$out.log" 2>&1; then
        echo "$c BUILD FAILED (see $out.log)"; continue
    fi
    mv "$out.log" "$out/build.log"
    make -s fnmatch $sel MOD=$mod >/dev/null
    exact=$(tail -1 "$out/diff/$mod.fn")
    miss=$(grep -v '^EXACT\|^#' "$out/diff/$mod.fn" | awk '{print $2}' | tr '\n' ' ')
    echo "$c | $exact | $miss"
done
