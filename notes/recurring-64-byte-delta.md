# The recurring +-64 byte size delta (shape)

Scope: non-identical modules and their built-target size delta (make compare). EVERY delta is a
multiple of 64: -2048,-1856,-1664,-1536,-1344,-640,-256,-192,-128, and six +-64 cases
(+64: ConPlatformDxe, SecMain, TdTcg2Dxe; -64: GSetup, PeiCore, TdxDxe). This is the 64-byte
section/file alignment from DLINK_FLAGS `-z max-page-size=0x40`.

Where the 64 lives: entirely in .TEXT. For every +-64 module, PE section headers show .data and
.reloc byte-identical to the target (just shifted by 0x40), and the debug directory is size 28 in
both. So RULED OUT: debug-directory / CodeView PDB-path-length, .reloc padding, .data, and (the
.text tail content matches, same data shifted) a trailing data object / tail padding. The delta is
in .text content/layout.

Not isolable as an independent cause:
- gapaudit net 0 for these modules is CODE-only (it truncates at target_code_end); the +-64 is
  beyond the matched code.
- ALL six +-64 modules are ALSO heavily reordered (ndiff 12k-50k). There is NO module with
  order-matching-but-size-off; pure-reorder modules (Shell, DriverHealthManagerDxe, IoMmuDxe...)
  have delta 0. So the +-64 only appears together with the emergent library/layout reorder.
- Most plausibly: inter-function / section alignment padding that lands on a different 64-byte
  boundary under the different layout (sign varies +/-, magnitude always exactly one 64-block),
  i.e. a side-effect of the reorder, not a separate data object. (A real missing/extra data object
  would show a consistent sign and surface in gapaudit; neither holds.)

Conclusion: the +-64 is a .text alignment/layout artifact ENTANGLED with the parked emergent
library-order problem (G24 class), not an independent lever. It will resolve if/when the order is
matched; it does not by itself unlock any module (none is order-clean-but-size-off). lane1's
debug/reloc/.data/CodeView hypotheses are ruled out.
