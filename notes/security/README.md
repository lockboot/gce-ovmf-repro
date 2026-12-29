# Security analysis — GCE Confidential VM (TDX) firmware

This directory is a security analysis of the firmware Google runs in GCE Confidential VMs (TDX),
produced as part of a wider effort to raise trust in that offering by **reproducing the firmware from
auditable source**. The reproduction is complete: the from-source firmware volume hashes identically to
Google's released image, and its SHA-384 equals the digest Google's Confidential-Computing TCB
endorsement is signed over (verified against Google's pinned root). The analysis below therefore
describes Google's actual shipped bytes, read through human-auditable source.

## Threat model

Google's own: the **host (hypervisor/VMM) is untrusted**. TDX hardware keeps it out of guest memory; the
question this analysis asks is what a malicious or compromised host can still do *to a guest* through
the firmware — what it controls, what it can make the firmware do, and what a relying party can and
cannot trust from attestation.

## What this analysis is, and what it is not (publication note)

Everything here is derived from analysing an already-public shipped binary, and **nothing here grants an
attacker a new capability against a guest's confidentiality or integrity** beyond what the untrusted-host
model already assumes. The firmware's code identity (MRTD) and the measured-boot record (RTMR/CCEL)
hold — append-only, no forge or suppress, measure==execute with no TOCTOU — so a verifier that pins
firmware identity and replays the log sees exactly what ran. There is no memory-*write*, no code-exec,
no host-reads-guest-memory, and no cross-guest primitive anywhere in the review.

The findings split into:
- **Design / trust-model** — properties of the intended confidential-VM design (Secure Boot delegated to
  the host, host-served variables, a host-enforced variable "lock", host-shaped platform configuration).
  These are posture, not defects.
- **Memory-safety** — three verified host-triggerable out-of-bounds *reads* (F1/F2/F4). These are real
  bugs, but their realised impact under the untrusted-host model is firmware/OS disclosure *within a
  single guest* plus denial of service — neither breaks the security boundary (the host already owns the
  inputs and the variable store; DoS is free to the host regardless).
- **Open questions / platform gaps** — host-supplied, attestation-unbound inputs (ACPI tables most
  sharply; see `acpi-tables.md`), the two host-side-only call selectors, and the unpublished reference
  values a verifier would need.

Because it arms no one against GCE customers that the threat model does not already arm, and is built
from public bytes, this material is publishable without embargo. (A courtesy notice to Google about the
memory-safety reads F1/F2 is reasonable good form but not a blocker.) Where a reader expects "serious
vulnerability," the honest framing is "real but non-boundary-breaking under the untrusted-host model."

## Documents

- **`SECURITY.md`** — the authoritative findings: the malicious-hypervisor risk summary and the ranked
  per-finding entries. Start here for "what can the host do."
- **`pvuefi-host-interface.md`** — specification of GCE's undocumented paravirtual UEFI (PvUefi)
  host/guest interface and exactly how the firmware uses each call. The protocol surface the guest
  trusts the host over.
- **`acpi-tables.md`** — host-supplied ACPI tables: what the firmware measures (and, crucially, doesn't),
  and the BadAML sideload concern that reproducible firmware alone does not close.
- **`measurement-map.md`** — what a TDX verifier can and cannot trust: MRTD, RTMR0–2, the CCEL, and which
  firmware/host inputs land in which register (or nowhere).
- **`patch-cve-status.md`** — GCE's OVMF posture against upstream edk2 security fixes (PixieFail and the
  post-2023 CVE sweep).
- **`gpt-measured-boot.md`** — the unhardened GPT parser on the measured-boot path (CVE-2024-13745).
- **`assembly-equivalence.md`** — provenance backbone: for the four functions (in two modules, both on
  the trust boundary — the host ACPI loader and the attacker-controlled CSV boot path) still shipped as
  hand-transcribed assembly (because our C would not compile byte-identically), the proof that the
  readable C is functionally equivalent to the shipped (Google-signed) bytes — so a review of the C is a
  review of what ships. Because these parse host-controlled input (the memory-safety attack surface),
  un-lifting them so the review reads the exact shipped bytes is a priority. The two Secure-Boot crypto
  lifts now build byte-identically from readable C (see `PATCHES.md` G270).

`slop/` holds the internal working notes (per-task reviews, verification logs, superseded drafts) that
the documents above were distilled from; it is not part of the published analysis.
