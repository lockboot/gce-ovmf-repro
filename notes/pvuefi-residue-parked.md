# PvUefiLib residues parked as compiler codegen (not source fixes), 2026-12-24 tip a43c446678

- PvUefiGetVariable: source already has 3 separate early-return NULL checks returning the same value.
  Image keeps 3 separate test;je and shrink-wraps the first (VendorGuid pre-prologue, bare ret);
  our -Oz merges them into an sete/or chain and does not shrink-wrap. Compiler branch-merge +
  shrink-wrap cost-model difference. No line-count-preserving source lever.
- PvUefiGetFirmwareInfo (~0.66): real target (Tcg2Dxe 0x55c7, size 0x127, ~10 calls) is the same
  size/call-count as ours (73 insns, 13) -- NOT the inlining the sweep's mis-paired 0x4f54 row
  (26 calls) suggested. Body-level register/branch codegen residue.
- PvUefiPortIOCall: image keeps Size in r14 across the fn and re-leas the &mRequest base per loop
  (needs a 4th callee-saved r12); ours hoists Request into r14 and reuses it (3 callee-saved).
  Register-allocation residue; inline-base source lever is speculative. Timeboxed if revisited.

Genuine source fix found and MERGED: PvUefiGetNextVariableName -- image does NOT validate parameters;
removed our NULL check (0f998f409f -> G21).

X509GetTbsCert: image returns void (tail never sets rax); caller CryptX509PvUefi.c:300 uses
!EFI_ERROR(...). Needs decode of the image caller's success mechanism before any edit (security path;
lane1-coord takes decoded behaviour to the user). See [[gonevirtual-dce-lever]].
