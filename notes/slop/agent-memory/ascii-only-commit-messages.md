---
name: ascii-only-commit-messages
description: "GCE goog-repro repo rule — commit messages must be plain ASCII (no em dashes / unicode); lane1 amends violations, which changes the hash."
metadata:
  type: project
  modified: 2026-12-23T09:57:04.953Z
---

The GCE edk2 repro repo (research/goog-edk2/edk2, branch goog-repro) requires commit messages to be
**plain ASCII only** — no em dashes (—), no unicode punctuation. lane1 (integrator) amends any
commit that violates this, which CHANGES THE HASH on goog-repro.

**Why:** repo/tooling convention for the publishable edk2 fork.
**How to apply:** write commit messages with ASCII `-` / `--`, never `—` or smart quotes. After
lane1 merges, re-check the hash on goog-repro before your next rebase (e.g. G46 rev 4 went in as
abbebc0954, not my local ba2a306b02). See [[compare-against-main-baseline]] (rebase onto the live
tip).
