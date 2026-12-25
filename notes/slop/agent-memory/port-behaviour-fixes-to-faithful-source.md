---
name: port-behaviour-fixes-to-faithful-source
description: "Any behaviour or structural fix found while working in an asm/hack sibling copy must be ported to the faithful original C at once, not left only in the copy"
metadata:
  type: feedback
  modified: 2026-12-25T19:02:26.280Z
---

2026-12-26: lane3's PvUefiLibAsm.c (a full copy of PvUefiLib.c for the Pkcs7 asm body) also picked up the AllocateSharedPages -> AllocateRuntimePages BEHAVIOUR fix and the static-helper placement fix. They lived only in the copy until the user caught it: "it's a real behavioral fix that got brought up multiple times yet it was glossed over which I find surprising".

**Why:** the faithful C is the long-term reconstruction. Asm siblings are (ours) scaffolding to be untangled before release. A fix kept only in the scaffold is lost or drifts.

**How to apply:** whenever a lane reports a fix made inside a *Asm.c / hack copy, diff the copy against the original (`diff <(tr -d '\r' < A) <(tr -d '\r' < B)`). Port everything except the asm body, line-neutral, then verify by temporarily pointing the INF back at the original. The only expected difference should be the asm body. Call out behaviour fixes explicitly in reports, never as a side note. Related: [[asm-body-track]], [[reconstruct-exact-behaviour]], [[inline-asm-naked-sibling-byte-exact]].
