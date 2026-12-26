# notes

Reference documents for the reproduction. Files directly in this directory and in `security/` are
maintained and describe the current state; `slop/` and `security/slop/` hold the working notes they
were distilled from.

| File | What it is |
|---|---|
| [`PATCHES.md`](PATCHES.md) | The patch ledger: every change applied to edk2 to reproduce Google's image, with its origin, the binary evidence for it, and what is ours. One entry per commit on the fork's `goog-repro` branch. |
| [`residuals.md`](residuals.md) | The six functions that match the image only through inline assembly, and how their readable C still differs. |
| [`security/`](security/) | Security review of Google's changes relative to upstream edk2 ([`security/SECURITY.md`](security/SECURITY.md) is the summary; see [`security/README.md`](security/README.md)). |
| [`metrics.csv`](metrics.csv) | History of the reproduction metrics, one row per measured commit: identical and differing modules, differing bytes, non-exact functions, layout agreement. Written by `make metrics`. |
| [`metrics.md`](metrics.md) | The latest per-module metrics table (empty now that every module is identical). Written by `make metrics`. |
| [`module-status.txt`](module-status.txt) | Status lines for modules that are not byte-identical, read by `tools/progress.py` (none left). |
| [`slop/`](slop/) | Intermediate working notes, the agents' memory notes, and [`slop/AGENT-LESSONS.md`](slop/AGENT-LESSONS.md), the techniques and pitfalls that carried over. Not maintained. |

Tools are documented in [`../tools/README.md`](../tools/README.md).
