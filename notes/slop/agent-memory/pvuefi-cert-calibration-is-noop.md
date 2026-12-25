---
name: pvuefi-cert-calibration-is-noop
description: "CORRECTED: the PvUefiLib cert-GUID fillers are LOAD-BEARING, not a dedup no-op. autogenshift/genmake-only reads STALE for cert removal; a full build shows removing one cert GUID is a net loss (167->176) and still does not fix AmdSevDxe's ctor."
metadata:
  type: project
  modified: 2026-12-24T05:11:22.595Z
---

CORRECTION (lane5, full-build test): the earlier "cert calibration is a dedup no-op" conclusion was WRONG. It was based on `make genmake` + `autogenshift`, which read STALE here -- autogenshift reported the AutoGen `-1` shift UNCHANGED after a cert-GUID removal, but a direct AutoGen.c grep after the same `genmake` shows ProcessLibraryConstructorList actually moved (AmdSevDxe 396->395). So the ~5s genmake+autogenshift sweep is unreliable for cert-line questions; VERIFY WITH A FULL `make build` + `make metrics`, never genmake/autogenshift alone.

Ground truth (removed gEfiCertSha224Guid from PvUefiLib.inf, full build): total non-exact 167 -> 176 (NET -9). It helps CpuDxe (+1) and Tcg2Dxe (+1) but regresses DxeCore (-1), PlatformPei (-1), PvUefiPei (-1), Tcg2Pei (-1), UiApp (-2). So the 11 cert fillers ARE load-bearing: the current count is calibrated to the majority of consumers, and no single shared cert count satisfies all (CpuDxe/Tcg2Dxe want fewer; the DxeCore/PlatformPei/PvUefiPei/Tcg2Pei/UiApp group needs the current count). In AmdSevDxe's closure PvUefiLib IS the sole cert declarer (no SecurityPkg/HashLibTdx/Tcg/Crypt lib), so the removal DOES shift its AutoGen -1 -- but AmdSevDxe stayed 150/160, i.e. the -1 alone does NOT make its ProcessLibraryConstructorList byte-exact (there is a residual beyond __LINE__). So the shared-cert route is a dead end for AmdSevDxe: net loss AND insufficient.

Bottom line: do NOT touch the shared PvUefiLib.inf cert [Guids] block to chase a single module's ctor -1 -- it regresses the calibrated majority. AmdSevDxe's ctor -1 needs a per-module lever (which does not cleanly exist, since the only line it can drop is a shared cert GUID) PLUS a residual code fix; effectively blocked, parked. Contrast PvUefiRuntimeDxe, which had a single-consumer INF (PvUefiRuntimeLib.inf) with a unique non-cert filler (gEfiHobMemoryAllocModuleGuid) -> clean -1, went byte-exact (G74). See [[library-order-overdeclaration-levers]], [[pvuefilib-linecount-shifts-all-consumers]], [[decode-tooling-caveats]].
