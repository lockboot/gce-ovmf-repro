# notes/slop: working notes from the reproduction

These are intermediate notes written while reproducing `gce-ovmf-tdx-624ac419.fd`, mostly by AI coding
agents working in parallel "lanes" (lane1 integrated and verified; lane2 to lane6 investigated and
implemented). They are kept for the record, not maintained. Each note is dated and tied to a commit
("tip") that has since moved on; conclusions marked parked, open or a wall were often overturned later.
The current state is in `README.md`, `notes/PATCHES.md` and `notes/residuals.md`.

Start with [`AGENT-LESSONS.md`](AGENT-LESSONS.md): the techniques and pitfalls that carried over, written
for the next agent or person working on this. [`agent-memory/`](agent-memory/) holds the agents'
persistent memory notes verbatim, for detail behind those lessons.

## Index

Original plans (top level until 2026-12-26)
- `REPRODUCE.md`: the day-one handoff and reproduction approach (superseded by `README.md` and `notes/PATCHES.md`).
- `PVUEFI.md`: the first outline of PvUefiLib from the binary (superseded by the reconstructed
  `GooglePkg/Library/PvUefiLib`; its log is `tools/pvuefi-recon.md`).

Superseded status documents
- `residuals-history.md`: the per-function residual queue while modules were still differing (owners,
  holds, levers tried); replaced by `notes/residuals.md`.
- `release-procedure.md`: the first release-procedure draft; the release gate is now `make verify`
  and CI (see `README.md`).

Method and tooling
- `tooling-survey.md`: survey of existing IR/MIR and "find source that compiles to this binary" tools
  (decomp-permuter, cvise, Ghidra and others) and what was adopted.
- `idiom-variants.md`: the `tools/variants.py` harness for trying source idioms against target bytes.
- `regalloc-method-spike.md`: method spike on functions where only registers and stack slots differ.
- `verify-sweep.md`, `fnlint-sweep.md`, `calltargets-sweep.md`, `diff-sweep.md`: sweeps over the
  then-differing modules (layout-only quick wins, function lint, hidden call-target differences).
- `gap-audit.md`: audit of "functional" modules for target code our source did not produce.
- `recurring-64-byte-delta.md`: why every module size delta was a multiple of 64 (section alignment).

AutoGen and library order (edk2 build system)
- `autogen-shift.md`, `autogen-restructure-lane5.md`: `__LINE__` shifts in AutoGen.c per module and how
  they were closed with INF declarations.
- `ctor-list-diff.md`: library constructor order versus the image.
- `extra-lib-signature.md`: the shared "extra GCE library" signature behind several layout deltas.
- `liborder-basetools-hypothesis.md` (falsified: Google did not use a newer BaseTools sort),
  `liborder-basetools-sort-2026-12-23.md`, `sev-cluster-deplist-search.md` (dead end): link-order work.

Module investigations
- PvUefiLib (Google's host-call library): `pvuefi-rev6-refit.md`, `pvuefi-variable-fns.md`,
  `pvuefi-residue-parked.md`, `pvuefistreamout-tdvmcall.md`.
- FallbackEmulationLib (BdsDxe): `fallback-emulation-hlil.md` (behaviour decoded from the image),
  `fallback-helper-argorder.md`.
- QemuFwCfgAcpiPlatform: `qemufwcfg-g19-shape.md`, `qemufwcfg-g19-structure.md`, `g19-rev7-decode.md`.
- TDX: `tdx-g16-shape.md`, `tdxdxe-byte.md`, `tdtcg2dxe-missing-timerlib.md`.
- Others: `peicore-g25.md`, `secmain-triage.md`, `tcg2configpei-85.md`, `treeacpi-tcg2dxe-lib-gaps.md`.
