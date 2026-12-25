#!/usr/bin/env bash
# ghidradiff.sh MODULE FN [SNAP]
# Decompile FN in the IMAGE module and OUR module with Ghidra (identical options), normalise the
# decompiler noise, and diff the pseudo-C. A pure register/spill/scheduling difference yields
# IDENTICAL pseudo-C (exit 0, "PSEUDO-C IDENTICAL"); a source/behaviour difference shows as a diff.
# Read-only on edk2. Requires OpenJDK 25 (Ghidra 12.2).
set -euo pipefail
MODULE="${1:?MODULE}"; FN="${2:?FN}"; SNAP="${3:-clang-llvmorg-24-init-211-g4584a648-1}"
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/.." && pwd)"
export JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-25-openjdk-amd64}"
GHIDRA="${GHIDRA_HOME:-}"
for g in "$GHIDRA" "$ROOT/work/ghidra_12.2_PUBLIC" "$ROOT/../ghidra_12.2_PUBLIC"; do [ -n "$g" ] && [ -x "$g/support/analyzeHeadless" ] && { GHIDRA="$g"; break; }; done
[ -x "$GHIDRA/support/analyzeHeadless" ] || { echo "ghidradiff: Ghidra not found (set GHIDRA_HOME)"; exit 2; }
HL="$GHIDRA/support/analyzeHeadless"
SDIR="$HERE/ghidra"; OUT="$ROOT/out/$SNAP"
SC="$(mktemp -d "${TMPDIR:-/tmp}/ghd.XXXXXX")"; trap 'rm -rf "$SC"' EXIT

# Materialise the target .efi + resolve both RVAs via fncmp (which prints built: and image start:).
( cd "$ROOT" && make -s asmdiff MOD="$MODULE" SNAP="$SNAP" >/dev/null 2>&1 ) || true
FNC="$(cd "$ROOT" && python3 -I tools/fncmp.py "$MODULE" "$FN" 2>&1 || true)"
OURS_RVA="$(sed -n 's/.*built: \(0x[0-9a-f]*\).*/\1/p' <<<"$FNC" | head -1)"
IMG_RVA="$(sed -n 's/.*image start: \(0x[0-9a-f]*\).*/\1/p' <<<"$FNC" | head -1)"
eval "$(cd "$ROOT" && python3 -I tools/copyresolve.py "$OUT" edk2/Build/OvmfX64/DEBUG_CLANGDWARF "$MODULE" 2>/dev/null || true)"
OURS_EFI="$OUT/$MODULE.efi"; IMG_EFI="$OUT/diff/tgt/${TGTNAME:-$MODULE}.efi"
[ -n "$OURS_RVA" ] && [ -n "$IMG_RVA" ] || { echo "ghidradiff: could not resolve RVAs for $MODULE.$FN"; echo "$FNC" | tail -3; exit 2; }
[ -f "$OURS_EFI" ] || { echo "ghidradiff: missing $OURS_EFI"; exit 2; }
[ -f "$IMG_EFI" ]  || { echo "ghidradiff: missing $IMG_EFI (run make asmdiff MOD=$MODULE)"; exit 2; }
echo "ghidradiff $MODULE.$FN  ours $OURS_EFI @ $OURS_RVA   image $IMG_EFI @ $IMG_RVA"

dc () {  # dc <efi> <rva> <outc>
  timeout 700 "$HL" "$SC" "p$(basename "$3")" -import "$1" \
    -postScript DecompDump.java "$2" "$3" -scriptPath "$SDIR" -deleteProject >"$SC/$(basename "$3").log" 2>&1
  grep -q "GHIDRADIFF_OK" "$SC/$(basename "$3").log" || { echo "ghidradiff: decompile failed for $1 @ $2:"; grep -iE "GHIDRADIFF_FAIL|Exception" "$SC/$(basename "$3").log" | head; exit 3; }
}
dc "$OURS_EFI" "$OURS_RVA" "$SC/ours.c"
dc "$IMG_EFI"  "$IMG_RVA"  "$SC/img.c"
python3 "$SDIR/ghnorm.py" "$SC/img.c"  > "$SC/img.n"
python3 "$SDIR/ghnorm.py" "$SC/ours.c" > "$SC/ours.n"
if diff -q "$SC/img.n" "$SC/ours.n" >/dev/null; then
  echo "=> PSEUDO-C IDENTICAL ($MODULE.$FN): register/scheduling-only difference"
  exit 0
else
  echo "=> PSEUDO-C DIFFERS ($MODULE.$FN): source/behaviour difference"
  diff -u "$SC/img.n" "$SC/ours.n" | sed 's,^,  ,' | head -80
  exit 1
fi
