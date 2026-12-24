#!/usr/bin/env bash
#
# resync-lane.sh <laneDir> <laneBranch> [--force]
#
# Re-sync a lane workspace to the live goog-repro tip and confirm it matches the
# integrator's main checkout. Does, in one go:
#   1. reset the lane's edk2 worktree branch to the live goog-repro tip (from main);
#   2. copy tools/, patches/ and the Makefile from the main checkout (read-only source);
#   3. delete the generated Conf/{tools_def,build_rule,target}.txt so edksetup
#      regenerates them from the current templates (fixes stale RC=llvm-rc etc.);
#   4. clean build (genmake + compile from scratch);
#   5. compare, and print the lane gate + non-exact total next to main's, with a
#      clear MATCH / MISMATCH line.
#
# It NEVER writes to the main checkout. The main checkout is located from the lane's
# own git worktree (--git-common-dir), so the script works wherever it is invoked.
#
# <laneDir> is the lane workspace directory (absolute, or relative to the cwd), e.g.
# work/build. <laneBranch> is the lane's edk2 branch, e.g. pvuefi-repro. With --force
# a dirty lane worktree is reset anyway (uncommitted edk2 changes are lost).
#
set -euo pipefail

# Step 2 overwrites the lane's tools/ (which may hold this very script). bash reads a script
# incrementally, so run from a private temporary copy to survive being overwritten mid-run.
if [ -z "${RESYNC_LANE_REEXEC:-}" ]; then
  tmp=$(mktemp "${TMPDIR:-/tmp}/resync-lane.XXXXXX")
  cp "$0" "$tmp"
  RESYNC_LANE_REEXEC=1 RESYNC_LANE_SELF="$tmp" exec bash "$tmp" "$@"
fi
trap 'rm -f "${RESYNC_LANE_SELF:-}"' EXIT

die() { echo "resync-lane: $*" >&2; exit 1; }

[ $# -ge 2 ] || die "usage: resync-lane.sh <laneDir> <laneBranch> [--force]"
LANE_ARG=$1
BRANCH=$2
FORCE=0
[ "${3:-}" = "--force" ] && FORCE=1

# Resolve the lane dir and its edk2 worktree.
LANE=$(cd "$LANE_ARG" 2>/dev/null && pwd) || die "lane dir not found: $LANE_ARG"
LANE_EDK2="$LANE/edk2"
[ -d "$LANE_EDK2" ] || die "no edk2 worktree at $LANE_EDK2"

# Locate the main checkout from the lane worktree's shared git dir. For a linked
# worktree --git-common-dir is <main>/edk2/.git; its grandparent is the main checkout.
COMMON=$(git -C "$LANE_EDK2" rev-parse --path-format=absolute --git-common-dir) \
  || die "cannot resolve git common dir for $LANE_EDK2"
MAIN=$(cd "$(dirname "$COMMON")/.." && pwd) || die "cannot resolve main checkout"
[ -f "$MAIN/Makefile" ] && [ -d "$MAIN/tools" ] || die "main checkout looks wrong: $MAIN"
[ "$LANE" != "$MAIN" ] || die "laneDir resolves to the main checkout; refusing"

echo "resync-lane: lane=$LANE branch=$BRANCH"
echo "resync-lane: main=$MAIN (read-only source)"

# --- 1. reset the lane branch to the live goog-repro tip ---------------------
TIP=$(git -C "$MAIN/edk2" rev-parse goog-repro) || die "no goog-repro in $MAIN/edk2"
if [ "$FORCE" -ne 1 ] && [ -n "$(git -C "$LANE_EDK2" status --porcelain)" ]; then
  die "lane edk2 worktree is dirty; commit/stash it or pass --force (reset --hard would discard it)"
fi
cur=$(git -C "$LANE_EDK2" symbolic-ref --short HEAD 2>/dev/null || echo "")
[ "$cur" = "$BRANCH" ] || git -C "$LANE_EDK2" checkout "$BRANCH" \
  || die "cannot checkout $BRANCH in the lane worktree"
git -C "$LANE_EDK2" reset --hard "$TIP"
echo "resync-lane: $BRANCH reset to goog-repro tip ${TIP:0:10}"

# --- 2. copy tools/ and the Makefile from main (never the other way) ---------
cp -a "$MAIN/tools/." "$LANE/tools/"
cp -a "$MAIN/Makefile" "$LANE/Makefile"
# Build-time dependency patches (B100): `make build` applies patches/*/*.patch, so lanes need them too.
if [ -d "$MAIN/patches" ]; then mkdir -p "$LANE/patches" && cp -a "$MAIN/patches/." "$LANE/patches/"; fi
echo "resync-lane: tools/, patches/ and Makefile synced from main"

# --- 3. drop generated Conf files so edksetup regenerates them ---------------
for f in tools_def.txt build_rule.txt target.txt; do
  rm -f "$LANE_EDK2/Conf/$f"
done
echo "resync-lane: deleted generated Conf/{tools_def,build_rule,target}.txt"

# --- 4. clean build (regenerates makefiles/AutoGen and the Conf files) -------
echo "resync-lane: clean build ..."
( cd "$LANE" && make build CLEAN=1 ) >/dev/null || die "clean build failed"

# --- 5. compare, then gate + non-exact vs main -------------------------------
mkvar() { make -C "$LANE" -s --eval="__pv:;@echo \$($1)" __pv 2>/dev/null; }
OUT=$(mkvar OUT); TARGET_FD=$(mkvar TARGET_FD)
[ -n "$OUT" ] && [ -n "$TARGET_FD" ] || die "could not read OUT/TARGET_FD from the Makefile"

( cd "$LANE" && make -s compare ) > "$LANE/$OUT/compare.txt" || die "compare failed"
LANE_GATE=$(tail -1 "$LANE/$OUT/compare.txt")
# metrics.py prints: "TOTAL <n> DIFF modules: <b> differing bytes; <x> of <y> functions not exact"
LANE_NX=$( ( cd "$LANE" && python3 -I tools/metrics.py "$TARGET_FD" "$OUT" "$OUT/compare.txt" ) 2>/dev/null \
            | sed -n 's/.*; \([0-9][0-9]*\) of [0-9][0-9]* functions not exact.*/\1/p' | tail -1 )

# Main's reference: gate from work/compare-main.txt, non-exact from the last metrics.csv row.
MAIN_GATE=""; [ -f "$MAIN/work/compare-main.txt" ] && MAIN_GATE=$(tail -1 "$MAIN/work/compare-main.txt")
MAIN_NX=""; [ -f "$MAIN/notes/metrics.csv" ] && MAIN_NX=$(tail -1 "$MAIN/notes/metrics.csv" | cut -d, -f6)

echo
echo "  lane gate : $LANE_GATE"
echo "  main gate : ${MAIN_GATE:-<no work/compare-main.txt>}"
echo "  lane non-exact : ${LANE_NX:-?}"
echo "  main non-exact : ${MAIN_NX:-<no notes/metrics.csv>}"
echo

if [ -n "$MAIN_GATE" ] && [ "$LANE_GATE" = "$MAIN_GATE" ] \
   && [ -n "$LANE_NX" ] && [ -n "$MAIN_NX" ] && [ "$LANE_NX" = "$MAIN_NX" ]; then
  echo "resync-lane: MATCH (gate and non-exact total equal main)"
  exit 0
else
  echo "resync-lane: MISMATCH (lane does not match main; investigate)"
  exit 1
fi
