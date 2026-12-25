# Reproducing GCE's virtual firmware: approach and instructions

Handoff for an agent/engineer starting the reproduction effort. Self-contained; read `notes/security/slop/NOTES-GOOG-EDK2.md`
in this directory for the full findings, and `README.md` for the artifacts and tooling. This dir is
gitignored.

## Read this first: what "reproduce" can and cannot mean here

There are **two different targets**, with very different feasibility:

1. **The OVMF firmware** (`images/gce-ovmf-*.fd`): Google does **not** publish its source, so you
   reconstruct the patches by RE. Byte-identical **per module** is nonetheless a realistic goal, pinned to
   one specific released `.fd`. The obstacles and why each is tractable:
   - **Google patches are not published** (`GooglePkg`: `GSetup`, `PvUefiPei`, `PvUefiRuntimeDxe`, plus
     `PVUEFI_CALL` patches in ~9 standard modules). Reconstruct them: diff the shipped module's HLIL
     against the upstream source of that module, deduce the patch, apply, rebuild, compare, iterate until
     the bytes match. Bounded set; the measured-boot modules are upstream + a small host-call patch.
   - **The per-build path hash is recoverable, not a blocker.** The DEBUG modules embed the absolute build
     path `/build/work/<hash>/google3/blaze-out/.../ovmf_x64_csm_debug_edk2_files_dir/...` in `.text`/`.data`
     (it is the `__FILE__` string from `ASSERT`/`DEBUG` macros, so it is part of the measured bytes). The
     `<hash>` differs per build, but it is present in the target binary, so read it from the `.fd` you are
     reproducing and build in exactly that path. (Observed: SNP image `21bd0082bd73949badd01d34796c9bf10b8b`,
     TDX image `eeea154c3ea9f6621a3a6be172c940339747`.)
   - **The toolchain is the real unknown.** Google builds in Blaze/`google3` with CLANGDWARF; its exact
     clang version and compiler flags may differ from a stock edk2 `build` and are not published. This is
     what you pin empirically (next point).

   **Strategy that makes byte-identity achievable:** make an *unpatched* module byte-identical first (e.g.
   `Fat`, `EnglishDxe` - no `PvUefi`). Iterate base commit, clang version, flags, `SOURCE_DATE_EPOCH`, and the
   `/build/work/<hash>/...` path until one unpatched module matches exactly. That single match reverse-engineers
   the whole build environment. From then on, **every byte that differs in a patched module is Google's
   patch**, which you reconstruct from the HLIL and apply until that module matches too. If no unpatched
   module can be made byte-identical (Blaze flags not recoverable), fall back to module-level
   code-equivalence (same code, differences explained) - still enough for the trust question.

2. **The SVSM** (`images/svsm/*.igvm`): Google **does** publish source
   (`github.com/GoogleCloudPlatform/coconut-svsm`) with a `BUILDING.md` that aims for a reproducible
   build on a "best-effort basis." Each `*.igvm.json` names the `github_git_hash` it was built from.
   This is a genuine byte/measurement reproduction target and is far more tractable than the OVMF.
   **Start here if you want a win**: it can actually confirm a published measurement.

Target byte-identity **per module, pinned to one released `.fd`**, via the unpatched-module-first
strategy above. If the toolchain cannot be pinned exactly, the fallback claim still holds: "every
measured-boot-critical module reproduced to code-equivalence from edk2-stable<tag>, the only deltas being
the reconstructed PvUefi host-call patches" - sufficient for the trust question either way.

## What is already known (from notes/security/slop/NOTES-GOOG-EDK2.md)

- Base: Google says the fork is on **`edk2-stable202302`** + patches (issue #38, 2024-08). But our 2026
  binaries carry `AmdSvsmLib` and `Found SVSM vTPM` (added upstream after 202302), so the actual base is
  either a newer stable tag or 202302 with backports. **Confirm before building.**
- Toolchain: **CLANGDWARF**, **DEBUG** build, X64. Legacy CSM present (`LegacyBiosDxe`; bucket path
  `ovmf_x64_csm`). No SMM modules.
- Secure Boot verify and UEFI variables are **delegated to the host** via `PvUefi` (so those modules are
  patched and will not match upstream).
- `GSetup` reports build date 2025-01-10 09:00:00 (a likely fixed `SOURCE_DATE_EPOCH`).
- 117 modules; 15+ already extracted to `modules/tdx/` and `modules/snp/`, several with Binary Ninja
  HLIL (`modules/tdx/*.txt`). Tools in `tools/` (`fvscan.py`, `extract-modules.py`, `hlil.py`).

## OVMF approach, step by step

### Phase 0 - pin the base and the patch surface
- Use `fvscan.py` to list all modules + their embedded source paths for both `.fd`.
- Separate **unpatched** standard edk2 modules (the reproduction target) from **patched** ones. Patched =
  the 3 `GooglePkg` modules + every module containing `PVUEFI_CALL` (grep the HLIL / the `.efi` strings):
  known so far `DxeCore, BdsDxe, PlatformPei, PlatformDxe, AmdSevDxe, Tcg2Pei, Tcg2Dxe, SecurityStubDxe,
  UiApp`. Patched modules cannot be byte-reproduced (source unknown); they get RE review instead.
- Confirm the exact edk2 tag: match strings/structure of a simple unpatched module (e.g. `Fat`,
  `EnglishDxe`) against edk2 tags; cross-check the SP800-155 firmware version (captures show "2.7") and
  the `AmdSvsmLib`/SVSM presence to bound the tag. Record the commit.

### Phase 1 - reconstruct the toolchain
- **edk2 does not use Blaze/Bazel.** Google wraps the edk2 build in a Blaze rule, but the actual build is
  edk2's own `BaseTools` (`build -t CLANGDWARF -a X64 -b DEBUG -p OvmfPkg/OvmfPkgX64.dsc`) invoking clang.
  Drive that directly; you do not need Blaze. `CLANGDWARF` flags are fixed by `Conf/tools_def.txt` for the
  base tag.
- **Clang version is not embedded** (checked: GenFw strips the comment/version section; only `__FILE__`
  survives). Pin it empirically: put several clang majors in the image (bracket ~13-18; the base tag's CI
  clang is the lower bound, the 2025 build date allows newer) and use the unpatched-module loop below to
  find the one that reproduces codegen. Also pin NASM, iasl/acpica, Python, and `BaseTools`.
- **Images, to avoid hunting packages:** base on a TianoCore build image
  (`ghcr.io/tianocore/containers/ubuntu-22-build:<tag>`, from github.com/tianocore/containers): it
  bundles the edk2 dep set (BaseTools prereqs, NASM, iasl, Python) that edk2 CI uses; verify clang +
  `ld.lld` are present in the tag. For swapping clang majors, layer apt.llvm.org `llvm.sh <N>` to get
  `clang-N` + `lld-N` side by side (13-18). Point edk2 at a chosen one with
  `export CLANG_BIN=/usr/lib/llvm-<N>/bin/` (CLANGDWARF resolves its binaries from `CLANG_BIN`), so the
  iterate-clang loop is a one-line change between builds. Note CLANGDWARF needs `lld`, not just clang.
- Build in Docker with the edk2 tree **bind-mounted at the exact workspace path** so `__FILE__` matches:
  `/build/work/<hash>/google3/blaze-out/k8-fastbuild/genfiles/third_party/edk2/ovmf_x64_csm_debug_workspace_dir/ovmf_x64_csm_debug_edk2_files_dir`
  (set as edk2 `WORKSPACE`; `Build/OvmfX64/...` under it then matches the shipped `.dll` debug paths too).
  Read `<hash>` from the target `.fd`. Do **not** use Google's `marketplace.gcr.io` base (needs a Google login).

### Phase 2 - build
- `OvmfPkg/OvmfPkgX64.dsc`, `-b DEBUG -t CLANGDWARF -a X64`, with the feature defines inferred from the
  module set (TPM2 on, Secure Boot on, CSM on, SMM off). Iterate the defines until the module set matches.
- Set `SOURCE_DATE_EPOCH` to the fixed date (try 2025-01-10 09:00:00 UTC, matching `GSetup`).

### Phase 3 - compare per module (byte-identity is the target)
Compare **modules**, not the whole `.fd`. Build at the target's exact `/build/work/<hash>/...` path so the
embedded `__FILE__` strings match; set `SOURCE_DATE_EPOCH`; let GenFw set the PE timestamp/checksum from
that. Then compare `.text`/`.data` byte-for-byte. Classify each module: **byte-identical / differs only in
a residual nondeterminism you can name / differs in code (= a patch to reconstruct)**. Use an unpatched
module reaching byte-identity as proof the environment is pinned before trusting any patched-module diff.

### Phase 4 - compare and review
- Extract the freshly-built modules with `extract-modules.py` and diff against `modules/tdx/*.efi`.
- For modules that still differ after normalization, compare the **decompilation** (Binary Ninja HLIL)
  function-by-function against `modules/tdx/*.txt`, not the bytes. `hlil.py` navigates the exports.
- For the patched modules, do not expect a match: characterize the delta (what the PvUefi patch adds),
  building on the host-delegation findings already in `notes/security/slop/NOTES-GOOG-EDK2.md`.

### Phase 5 - deliverable
A per-module table: `module -> reproduced (identical / path-only / code-diff / patched-unreproducible)`,
with the measured-boot-critical set called out: `DxeCore, SecurityStubDxe, Tcg2Dxe, TdTcg2Dxe, Tcg2Pei,
PeiCore`. The headline claim is about those: either "code-equivalent to edk2-stable<tag> apart from the
documented PvUefi patch" or "unexplained delta at <function>, needs review."

## SVSM approach (the tractable one)

- From a target `images/svsm/<measurement>.igvm.json`, read `github_git_hash`; `git checkout` that commit
  of `GoogleCloudPlatform/coconut-svsm`; follow its `BUILDING.md` (Docker toolchain, `OFFLINE=1`,
  `SOURCE_DATE_EPOCH=1`, needs the matching `ovmf_x64_csm_debug.fd` as `FW_FILE`).
- It produces `coconut-vanadium.igvm` and `coconut-vanadium-measurement.txt`. Compare the measurement
  against the `.igvm.json`'s `launch_measurement` and the bytes against the published `.igvm`.
- Caveat from Google: reproducibility is "best-effort, exact reproducibility cannot be guaranteed." A
  measurement match is the real success criterion; a byte match is a bonus.
- Note the SVSM embeds the OVMF binary (`FW_FILE`), so the SVSM measurement still inherits the
  unreproducible OVMF. The SVSM *code* is reproducible; the firmware it wraps is not.

## Honest conclusion to carry into any report

Byte-identical reproduction of the OVMF is not achievable with what Google publishes. The defensible
result is: the measured-boot modules are code-equivalent to a known edk2 base except for the host-delegation
patches, which are characterized; and the SVSM is reproducible from published source to its signed
measurement. The residual trust in Google is therefore scoped to (a) the unpublished OVMF patch source and
(b) the toolchain, not to the entire firmware.
