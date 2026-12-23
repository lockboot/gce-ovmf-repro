#!/bin/bash
# Create a lane workspace work/<name> quickly, entirely from local disk (no network).
#
# usage: tools/new-lane.sh <name> [<base ref, default goog-repro>]
#
# - edk2/ is a git worktree of the main checkout on a new branch <name>-repro.
# - edk2's submodules are cloned from the main checkout's copies (url.<local>.insteadOf), top level only:
#   a recursive init would also pull OpenSSL's own test submodules (krb5, pyca, wycheproof, ...) from
#   the network, and this build needs none of them.
# - BaseTools binaries and the main Build/ tree are copied in, and the new tree's source timestamps are set
#   from the main checkout for files of equal size, so the first `make build` is incremental instead of a
#   full rebuild (a fresh checkout stamps every file "now").
# - Makefile, Dockerfile, tools/ and images/ are copied; toolchains/ is a symlink.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
N=${1:?usage: tools/new-lane.sh <name> [base]}
BASE=${2:-goog-repro}
L=$R/work/$N
[ -e "$L" ] && { echo "$L already exists" >&2; exit 1; }
mkdir -p "$L/images" "$L/notes"

git -C "$R/edk2" worktree add -q -b "$N-repro" "$L/edk2" "$BASE"

cfg=(-c protocol.file.allow=always)
while read -r url path; do
  cfg+=(-c "url.$path.insteadOf=$url")
done < <(git -C "$R/edk2" submodule foreach -q 'echo "$(git config remote.origin.url) $toplevel/$sm_path"')
git -C "$L/edk2" "${cfg[@]}" submodule update --init -q

cp "$R/Makefile" "$R/Dockerfile" "$L/"
cp -r "$R/tools" "$L/tools"; rm -rf "$L/tools/__pycache__"
cp "$R"/images/*.fd "$L/images/"
ln -s "$R/toolchains" "$L/toolchains"

# Seed the build: BaseTools output and Build/, then align source timestamps with the main checkout.
for d in BaseTools/Source/C/bin BaseTools/Source/C/libs; do
  [ -d "$R/edk2/$d" ] && cp -a "$R/edk2/$d" "$L/edk2/$(dirname "$d")/"
done
find "$R/edk2/BaseTools/Source/C" -name '*.o' -newer "$R/edk2/BaseTools/Source/C/GNUmakefile" -printf '%P\0' 2>/dev/null \
  | (cd "$R/edk2/BaseTools/Source/C" && xargs -0 -r cp --parents -a -t "$L/edk2/BaseTools/Source/C/") || true
[ -d "$R/edk2/Build" ] && cp -a "$R/edk2/Build" "$L/edk2/"
rsync -rt --existing --size-only --exclude=.git --exclude=Build "$R/edk2/" "$L/edk2/"

echo "created $L (branch $N-repro at $(git -C "$L/edk2" rev-parse --short=10 HEAD))"
echo "next: cd $L && make -s build && make -s compare | tail -1"
