# ProcessLibraryConstructorList diff vs the image (library-order wall evidence)

lane5, 2026-12-24, tip 582fe99c0a. Read-only analysis (tools/ctorlist.py, decodes the image's ctor
call sequence and names each callee by byte-matching against our build via gapaudit.masked_run).
For lane4 (offline liborder oracle).

## Bottom line

ProcessLibraryConstructorList does NOT evidence a library-order or composition difference. In all 14
capped modules the image and our build call the SAME NUMBER of constructors, the image never calls a
constructor we lack (image-only is empty everywhere), and every reliably-distinguishable constructor
is in the SAME ORDER. The ctor-list non-exactness (funcmatch 0.77-0.88) is layout-dependent byte noise
(call displacements to constructors at different .text addresses, plus ASSERT_EFI_ERROR __LINE__
immediates), not a different library set or order. If a liborder wall exists it is in .text FUNCTION
PLACEMENT (link order), which the constructor CALL order does not track -- a different probe is needed
(compare function address order in .text, image vs ours), not this one.

## Per-module (all 14 capped modules)

| module | image ctors | our ctors | image-only | real our-only |
|---|---|---|---|---|
| AmdSevDxe | 9 | 9 | none | none (artifact) |
| BdsDxe | 14 | 14 | none | none (artifact) |
| GSetup | 6 | 6 | none | none (artifact) |
| PlatformDxe | 10 | 10 | none | none (artifact) |
| PlatformPei | 4 | 4 | none | none (artifact) |
| PvUefiPei | 2 | 2 | none | none |
| PvUefiRuntimeDxe | 11 | 11 | none | none (artifact) |
| QemuFwCfgAcpiPlatform | 10 | 10 | none | none (artifact) |
| SecurityStubDxe | 11 | 11 | none | none (artifact) |
| Tcg2ConfigPei | 3 | 3 | none | none |
| Tcg2Dxe | 18 | 18 | none | none (artifact) |
| Tcg2Pei | 8 | 8 | none | none (artifact) |
| Tcg2PlatformPei | 3 | 3 | none | none |
| TdTcg2Dxe | 10 | 10 | none | none (artifact) |

Counts are equal in every module and image-only is empty in every module -> no missing constructor,
no extra constructor, no composition difference.

## Why the apparent "our-only" findings are all naming artifacts

The decoder names an image call target by matching its masked body to one of our build's functions.
Many library constructors are EMPTY or TEMPLATE stubs with identical masked bodies, so distinct
constructors collide on a name:
  - UefiLibConstructor and PlatformDebugLibIoPortConstructor are both the 2-insn stub
    `xor eax,eax; ret` in our build -- indistinguishable. The "our-only UefiLibConstructor" in 9 DXE
    modules is the matcher naming the image's same-slot empty ctor as a duplicate of an earlier stub.
  - HashInstanceLibSha1/Sha256/Sha384/Sha512Constructor are a uniform 13-insn template, all
    masked-identical, in BOTH image and our build. The image shows "Sha1 x4"; ours shows the four
    distinct .map names; same bytes. The "our-only Hash256/384/512" in Tcg2Dxe/Tcg2Pei is an artifact.
  - PlatformPei's "QemuFwCfgInitialize/SimpleParserInit" our-only is the same class.
Also: ProcessLibraryConstructorList masks every constructor call to `call @`, so the call sequence is
invariant to constructor order and identity under masking; a reorder or substitution of
same-body constructors is invisible AND byte-harmless. The only thing in the masked body that can
differ is the per-entry ASSERT_EFI_ERROR machinery (present when a constructor returns EFI_STATUS,
absent for VOID), and across these modules that machinery matches.

## Recommendation for lane4

Treat the library composition and constructor-call order as CORRECT for these 14 modules -- this probe
clears them. Do not chase a constructor-list order/composition fix; there is nothing to fix here. If
the SEV/CPU "liborder wall" is real, it is about where library FUNCTIONS are placed in .text (the
linker's section order), not the AutoGen constructor list. The decisive probe for that is a diff of
the FUNCTION ADDRESS ORDER in .text (image vs our build) per module -- i.e. does the image place
library functions in a different order than our link does. I can build that probe next if you want it;
it is the thing ProcessLibraryConstructorList was hoped to be a proxy for but is not.

## Tool caveat

ctorlist.py cannot distinguish constructors with identical masked bodies (empty/template stubs). It is
reliable for counts, image-only/missing detection, and the order of non-trivial constructors; it is
NOT reliable for naming empty-stub constructors. The counts-equal + image-only-empty result does not
depend on naming and is solid.
