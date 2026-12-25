#!/bin/bash
# Integrator merge of lane commits onto goog-repro, with the charter's checks.
#
# usage: tools/merge-lane.sh [-n] <sha> [<sha> ...]     (run from the repo root, main checkout)
#   -n   pre-checks only (no cherry-pick, no build)
#
# For each commit, before touching the tree:
#   - commit message must be plain ASCII;
#   - added lines that are comments (// or /* or a bare #-comment in INF/DSC) are listed (warning:
#     the charter forbids explanatory comments; "(placeholder, ours)" lines are allowed);
#   - CRLF files must stay CRLF on every added line, and no file may be rewritten wholesale
#     (more than 50% of its lines changed and more than 40 lines);
#   - nothing under images/ or modules/, and no .efi/.depex/.fd blobs.
# Then: cherry-pick all commits in order, `make -s baseline` (must say BASELINE: IDENTICAL),
# `make -s compare`, and a no-loss check (no module that is IDENTICAL/REBASED in
# work/compare-main.txt may change state). On success work/compare-main.txt is refreshed and the new
# goog-repro SHAs are printed. On failure nothing is reset: the previous tip is printed so the
# integrator can decide (git -C edk2 reset --hard <prev>).
set -uo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
cd "$R"
E="git -C edk2"
TARGET_FD=${TARGET_FD:-images/gce-ovmf-tdx-624ac419.fd}
CHECK_ONLY=0
[ "${1:-}" = "-n" ] && { CHECK_ONLY=1; shift; }
[ $# -ge 1 ] || { sed -n '2,20p' "$0"; exit 2; }

fail=0
warn() { echo "  WARN: $*"; }
bad()  { echo "  FAIL: $*"; fail=1; }

for c in "$@"; do
  sha=$($E rev-parse --verify -q "$c^{commit}") || { echo "$c: not a commit"; exit 2; }
  echo "== $($E log -1 --format='%h %s' "$sha")"
  if $E log -1 --format=%B "$sha" | LC_ALL=C grep -qP '[^\x00-\x7F]'; then
    bad "commit message is not plain ASCII:"
    $E log -1 --format=%B "$sha" | LC_ALL=C grep -nP '[^\x00-\x7F]' | sed 's/^/        /'
  fi
  if $E diff --name-only "$sha~1" "$sha" | grep -qE '^(images|modules)/|\.(efi|depex|fd)$'; then
    bad "touches Google binaries / extracted modules"
  fi
  # Per-file checks.
  while read -r ins del path; do
    [ "$ins" = "-" ] && continue
    # A deleted file is an intended removal, not a rewrite.
    $E cat-file -e "$sha:$path" 2>/dev/null || continue
    old_lines=$($E show "$sha~1:$path" 2>/dev/null | wc -l)
    if [ "$old_lines" -gt 0 ] && [ $((ins + del)) -gt 40 ] && [ $((del * 2)) -gt "$old_lines" ]; then
      bad "$path: looks like a whole-file rewrite (+$ins/-$del of $old_lines lines)"
    fi
    if [ "$old_lines" -gt 0 ] && $E show "$sha~1:$path" | head -c 65536 | grep -q $'\r$'; then
      n=$($E diff "$sha~1" "$sha" -- "$path" | grep '^+' | grep -v '^+++' | grep -vc $'\r$')
      [ "$n" -gt 0 ] && bad "$path is CRLF but $n added line(s) are LF"
    fi
    case "$path" in
      *.inf|*.dsc|*.dec|*.fdf) cpat='^[+-]\s*#' ;;
      *) cpat='^[+-]\s*(//|/\*|\*/|\*\s|\*$)' ;;
    esac
    cl=$($E diff "$sha~1" "$sha" -- "$path" | grep -vE '^(\+\+\+|---)' | grep -E "$cpat" | grep -v 'placeholder, ours' | tr -d '\r')
    cadd=$(echo "$cl" | grep -c '^+'); cdel=$(echo "$cl" | grep -c '^-')
    if [ "$cadd" -gt 0 ]; then
      warn "$path: $cadd comment line(s) added, $cdel removed (net $((cadd - cdel))); no explanatory comments in source:"
      echo "$cl" | grep '^+' | head -8 | sed 's/^/        /'
    fi
  done < <($E diff --numstat "$sha~1" "$sha")
done

[ $fail -ne 0 ] && { echo "PRE-CHECK FAILED: nothing merged."; exit 1; }
[ $CHECK_ONLY -eq 1 ] && { echo "PRE-CHECKS PASSED (-n: nothing merged)."; exit 0; }

[ -z "$($E status --porcelain --untracked-files=no)" ] || { echo "edk2 worktree is dirty; aborting."; exit 1; }
prev=$($E rev-parse --short=10 HEAD)
echo "== cherry-pick onto goog-repro $prev"
if ! $E cherry-pick "$@" >/dev/null; then
  echo "CHERRY-PICK CONFLICT. Resolve or: git -C edk2 cherry-pick --abort  (tip was $prev)"; exit 1
fi
new=$($E log --format='%h' --abbrev=10 "$prev..HEAD" | tac | tr '\n' ' ')
# A second override-table block for the same module silently shadows the first (B72 near-miss).
if ! python3 -I tools/check-override-table.py edk2/BaseTools/Source/Python/Workspace/WorkspaceCommon.py; then
  $E reset -q --hard "$prev"; echo "OVERRIDE TABLE CHECK FAILED; goog-repro reset to $prev"; exit 1
fi

echo "== make baseline"
b=$(make -s baseline 2>&1 | tail -1)
echo "  $b" | cut -c1-120
case "$b" in *"BASELINE: IDENTICAL"*) ;; *) echo "BASELINE NOT IDENTICAL. Previous tip: $prev"; exit 1;; esac

echo "== make compare"
make -s compare > work/compare-new.txt 2>&1
tail -1 work/compare-new.txt
lost=$(join <(awk '$2=="IDENTICAL"||$2=="REBASED"{print $1,$2}' work/compare-main.txt | sort) \
            <(awk 'NF>=2{print $1,$2}' work/compare-new.txt | sort) | awk '$2!=$3')
gone=$(comm -23 <(awk '$2=="IDENTICAL"||$2=="REBASED"{print $1}' work/compare-main.txt | sort) \
                <(awk 'NF>=2{print $1}' work/compare-new.txt | sort))
if [ -n "$lost$gone" ]; then
  echo "LOSS against work/compare-main.txt:"; echo "$lost$gone" | sed 's/^/  /'
  echo "Previous tip: $prev (work/compare-main.txt left unchanged)"; exit 1
fi
gained=$(join <(awk 'NF>=2{print $1,$2}' work/compare-main.txt | sort) \
              <(awk '$2=="IDENTICAL"||$2=="REBASED"{print $1,$2}' work/compare-new.txt | sort) | awk '$2!=$3')
[ -n "$gained" ] && { echo "GAINED:"; echo "$gained" | sed 's/^/  /'; }
cp work/compare-new.txt work/compare-main.txt
echo "MERGED (no loss): $new"
# Second gate: the non-exact function count must not rise (catches __LINE__ shifts in shared files that
# cost exact functions without changing any module's IDENTICAL status).
if [ -f notes/metrics.csv ]; then
  OUTDIR=out/$(awk -F"?= *" "/^SNAP /{print \$2; exit}" Makefile | tr -d " ")
  before=$(tail -1 notes/metrics.csv | awk -F, '{print $6}')
  after=$(python3 -I tools/metrics.py "$TARGET_FD" "$OUTDIR" work/compare-main.txt 2>/dev/null | awk '/^TOTAL/{for(i=1;i<=NF;i++) if($i=="of"){print $(i-1); exit}}')
  if [ -n "$before" ] && [ -n "$after" ]; then
    if [ "$after" -gt "$before" ]; then
      echo "WARNING: non-exact functions ROSE $before -> $after (see make metrics / notes/metrics.md before committing the bookkeeping)"
    else
      echo "non-exact functions: $before -> $after"
    fi
  fi
fi
echo "Next: notes/PATCHES.md / notes/module-status.txt, make progress, commit main."
