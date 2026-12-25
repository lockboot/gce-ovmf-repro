---
name: line-directive-realignment
description: "C #line directive as a net-zero fix for an internal __LINE__ skew that can't be realigned by moving source lines"
metadata:
  type: reference
  modified: 2026-12-24T11:00:40.558Z
---

When a reconstructed function is byte-exact EXCEPT for one or more DebugAssert __LINE__ immediates
(ASSERT/ASSERT_EFI_ERROR embed __FILE__+__LINE__; DEBUG() does NOT embed __LINE__), and the skew is
INTERNAL (the assert is N lines earlier/later than the image but the function's total length matches,
so you can't just add/remove lines without shifting the exact neighbouring functions), use the C
`#line` directive (lane1-coord sanctioned this; user authorised in spirit). It's a source-visible
realignment hack -> its own PATCHES row category "(#line realignment, ours)".

Technique (NET LINE-COUNT NEUTRAL - replace EXISTING blank/comment/placeholder lines, never add):
- `#line N` makes the NEXT physical line be numbered N (and each line after N+1, N+2, ... until the
  next #line). Number-only form leaves __FILE__ unchanged.
- Put `#line <image_line>` on the blank line immediately BEFORE the assert -> the assert gets the
  image's __LINE__.
- Put `#line <restore>` on a blank line AFTER the assert (before the function end) so that line and
  everything below keep their ORIGINAL numbers -> no later function moves.
- Lines between the two directives are renumbered but that's harmless as long as none of them embed
  __LINE__ (verify: only asserts do).
- Label them: `#line 582 // (placeholder, ours: image __LINE__)` / `// (placeholder, ours: restore)`.

First use: G65 rev2 (03cbd28e0e), PlatformAddressWidthInitialization (OvmfPkg/Library/PlatformInitLib/
MemDetect.c). Two asserts 578->582 and 932->938; #line on blanks 577/596 and 931/936. d-ins 2 -> 0,
PlatformPei 358->359, zero regression. ALL-FUNCTION CHECK is mandatory (confirm only the target fn
changed). NOT a substitute for codegen fixes: only worth it when __LINE__ is the ONLY residual (e.g.
MemMap was skipped - its __LINE__ is ~5 of 41 d-ins, the rest is a shrink-wrap wall). Pair with the
real behaviour/structure fix first (here the 64-bit-window natural-align removal, G65 rev).
