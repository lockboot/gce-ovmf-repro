---
name: register-tie-verify-def-chain
description: "Before calling a 2-byte \"register coloring tie\" unsolvable, verify EACH register's definition chain to its slot -- it may be a BEHAVIOUR diff (distinct values) masquerading as a tie because both are same-length reg fields"
metadata:
  type: feedback
  modified: 2026-12-25T15:45:11.619Z
---

When a residual looks like a pure register-naming/coloring tie (e.g. "both registers hold the
same value, clang just picked a different one"), DO NOT conclude it's an unsteerable allocation
tie until you have traced EACH register's definition chain back to the stack slot / source value
it came from. Two registers that appear interchangeable may actually hold DISTINCT values from
distinct slots -- a real behaviour/source difference that only *looks* like a tie because both
are same-length register fields (so fncmp shows a 0-size "reg rename").

**Why:** TdxDxeEntryPoint's last 2 bytes were parked for many sessions (lane6 exhausted every
asm-pin/pointer/varbeam form) as a greedy rdi/r14 coloring tie. lane3 (fresh eyes) traced the
chain: at L518-519 the image's r14 was &SysReturnData (from the 0x48c8 `leaq 0x78(%rsp),%r14`,
never rewritten), NOT &ReturnData. The image reads TD_FIELD_TDCS_CTL into SysReturnData and checks
TOPOLOGY_READY on that FRESH re-read; ours read into ReturnData and checked the stale Features0.
A behaviour difference -> fix = use the right buffer -> fncmp EXACT (G260, TdxDxe IDENTICAL). My
"both hold the same value" read was the exact trap. See [[tdxdxeentrypoint-parked]].

**How to apply:** for any "reg tie" residual, before declaring it codegen-only: (1) find each
register's defining instruction and chase it to the slot/param/field; (2) check the two chains
resolve to the SAME source value -- if not, it's a behaviour/source difference you can fix. Only
after confirming identical values on EVERY path is it a true coloring/coalescing artifact.
Applied to ReadFileToNewBuffer F2 (lane6): verified the image's rsi=InfoStatus vs rbx=Status at
the return merge ARE the same returned value on every path (cmovsq sets Status=InfoStatus both
sides) -> genuinely a return-register coalescing artifact, not a behaviour diff. See
[[readfile-min-operand-order]].
