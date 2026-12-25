---
name: gce-bucket-contents
description: "What gs://gce_tcb_integrity holds beyond the target .fd (endorsements give build date + internal CL, no commit/map); neighbouring releases are natural experiments"
metadata:
  type: reference
  modified: 2026-12-24T17:33:27.119Z
---

Bucket `https://storage.googleapis.com/gce_tcb_integrity/` (JSON listing: `/storage/v1/b/gce_tcb_integrity/o`), checked 2026-12-24:
- `ovmf_x64_csm/`: 47 `.fd` + 47 `.fd.signed` (VMGoldenMeasurement protobuf: f1 timestamp, f2 Google-internal CL number, f4 signer cert, f5 SHA-384, f7 SEV-SNP per-vCPU measurements, f8 TDX; **no git commit field, no maps/symbols/logs**), 804 `.binarypb` (endorsements per measurement), `svsm/*.igvm` (+2 json).
- `intel_rims/*.textproto` (TDX / Confidential Space reference integrity manifests).
- Target 624ac419: built 2026-07-31, CL 957008435 (consistent with pinned clang snapshot 2026-07-17). Nearest sibling ccbdef3b built 2026-07-24 (CL 953203955): identical .text in 74/117 modules; .data differs only by the build path hash string. Earlier 41f1ba77 (2026-06-26): 63/117 identical .text.
- Use: sibling releases are natural experiments (what changed in a week, e.g. PvUefiLib consumers' __LINE__ deltas), and older builds test whether parked "compiler-looking" functions change with Google's toolchain over time. Related: [[byte-identical-is-the-goal]].
