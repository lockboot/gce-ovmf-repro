---
name: release-goal-fd-from-source-then-unwrap-asm
description: "User's end goal (2026-12-26) - whole .fd from source with a limited, known set of asm lifts, verified against Google's detached signature and attested by GitHub CI; afterwards unwrap the asm from the inside out"
metadata:
  type: project
  modified: 2026-12-25T21:57:31.111Z
---

User, 2026-12-26, approving the InstallQemuFwCfgTables asm body (last module): the win is to **produce the .fd independently from source, with a limited and known number of assembly lifts**, verify it with Google's official detached signature (.fd.signed), and attest the build with GitHub CI. After that, go back through the asm-lifted files and reconstruct them from the inside out: extract pieces back into C/inlines, keeping only the necessary asm bridge as a shell.

**Why:** byte-exactness is all-or-nothing. Getting the whole image verified first gives a concrete, attestable result and turns the remaining work into a small targeted area.

**How to apply:**
- Prioritise reaching a full-.fd hash match plus signature verification over polishing individual lifts.
- Keep every asm lift listed and labelled (ours) (README "Scaffolding to untangle" row, PATCHES) so the set stays limited and known.
- Port any real fix into the faithful C ([[port-behaviour-fixes-to-faithful-source]]).
- Do the inside-out unwrapping only after the image verifies.
- Remaining non-source piece to keep visible: the Csm16 (SeaBIOS) binary stand-in.

Related: [[asm-body-track]], [[endorsement-signature-gate]], [[release-model-decision]].
