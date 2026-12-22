#!/bin/sh
# Build every module of the target image individually (edk2 build -m) and compare each one.
#
# usage: tools/module-matrix.sh <SNAP> [TARGET_FD]
#
# The INF for each module comes from the debug build path embedded in the target image
# (.../X64/<dir>/<base>/DEBUG/<Name>.dll -> <dir>/<base>.inf). Modules built under a FILE_GUID
# override directory are skipped (built as a side effect of their base INF). Build failures are
# recorded, not fatal. Output: out/<SNAP>/matrix.txt (one line per module) plus the usual .efi/.map.
# Run from research/goog-edk2.
set -u
snap=$1; fd=${2:-images/gce-ovmf-tdx-624ac419.fd}
out=out/$snap
rm -rf "$out" edk2/Build/OvmfX64
mkdir -p "$out/logs"
python3 -I tools/fvscan.py "$fd" | grep '\.dll$' | grep -vE '/[0-9a-f]{8}-[0-9a-f-]{27}/' \
    | sed -E 's#^DEBUG_CLANGDWARF/X64/(.*)/([^/]+)/DEBUG/[^/]+\.dll$#\1/\2.inf#' | sort -u > "$out/infs.txt"
: > "$out/failed.txt"
for inf in $(cat "$out/infs.txt"); do
    name=$(basename "$inf" .inf)
    if [ ! -f "edk2/$inf" ]; then echo "$inf MISSING-INF" >> "$out/failed.txt"; continue; fi
    if ! make build SNAP="$snap" CLEAN=0 MODULE="$inf" > "$out/logs/$name.log" 2>&1; then
        echo "$inf BUILD-FAILED" >> "$out/failed.txt"
    fi
done
python3 -I tools/compare.py "$fd" "$out" > "$out/matrix.txt"
tail -1 "$out/matrix.txt"
echo "failed: $(wc -l < "$out/failed.txt") (see $out/failed.txt)"
