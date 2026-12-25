---
name: dsc-pcd-section-must-match-dec-type
description: "A DSC PCD-value override must sit in the [Pcds*] section matching the PCD's DEC-declared type; placing it under the wrong section header (e.g. after [PcdsDynamicDefault]) errors \"Type [Dynamic] doesn't match [...]\""
metadata:
  type: reference
  modified: 2026-12-25T18:38:59.284Z
---

In an edk2 DSC, a PCD value override (`token.Pcd|value`) is governed by the SECTION HEADER it falls
under, and that section must match one of the PCD's DEC-declared types. DEC declares a PCD under a
section like `[PcdsFixedAtBuild, PcdsPatchableInModule]`; a value set in the DSC's `[PcdsFixedAtBuild]`
is fine, but the SAME line placed (even many lines later) under a different active header such as
`[PcdsDynamicDefault]` makes the build system treat it as Dynamic and fail with
`error 3000: Type [Dynamic] of PCD [...] in DSC file doesn't match the type [PatchableInModule]
defined in DEC file` (or similar). Sections run until the next `[...]` header, and an `!include` of a
`.dsc.inc` can leave a different section active. So: check the ACTIVE section at your insertion point
(the nearest preceding `[Pcds*]` header), not just a nearby PCD line.

Concretely (lane3, 2026-12-26, making GCE SecurityStubDxe byte-identical): setting
`gEfiSecurityPkgTokenSpaceGuid.PcdFixedMediaImageVerificationPolicy|0x03` (DEC type
[PcdsFixedAtBuild, PcdsPatchableInModule]) in OvmfPkgX64.dsc had to go in the `[PcdsFixedAtBuild]`
block (ends at the `[PcdsDynamicDefault]` header), not among the SecurityPkg lines lower down which
are already inside `[PcdsDynamicDefault]`. That one PCD (image=0x03 DEFER vs DEC default 0x04 DENY;
only SecurityStubDxe consumes it) was the last byte to SecurityStubDxe IDENTICAL. See
[[inline-asm-naked-sibling-byte-exact]] and [[external-linkage-emission-order]] for the rest of that
module's reconstruction.
