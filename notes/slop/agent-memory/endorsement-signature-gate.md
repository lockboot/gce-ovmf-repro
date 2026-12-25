---
name: endorsement-signature-gate
description: How to cryptographically verify GCE firmware endorsements (release final gate)
metadata:
  type: reference
  modified: 2026-12-24T20:06:27.671Z
---

GCE OVMF endorsement = gs://gce_tcb_integrity/ovmf_x64_csm/<sha384>.fd.signed, a VMLaunchEndorsement
protobuf: field1 = serialized VMGoldenMeasurement, field2 = 512B RSA-4096 signature over field1.
Golden: f4=signer cert (DER, CN=GCE-uefi-signer O=Google), f5=firmware SHA-384 (== bucket object name
== sha384 of the .fd), f6=PEM CA bundle (self-signed root CN=GCE-cc-tcb-root). No detached sibling
sig (all .sig/.pem/.crt 404); chain is self-contained.

Signature scheme (empirical): endorsement sig = RSA-4096 **PSS, SHA-256, salt=digest len (32)** over
golden bytes with the signer key; signer cert signed by root (RSASSA-PSS); root self-signed RSA-4096.

Trust anchor (out-of-band, non-circular): Google publishes the root at
https://pki.goog/cloud_integrity/GCE-cc-tcb-root_1.crt (Google Cloud "Verify a Confidential VM
instance's firmware"). Byte-identical to the embedded root. PIN:
  cert SHA-256 e876bc6978bf4f3da445f98a0a82363c8c0bae5a1fc033c6df65846a6cb0f18c
  SPKI SHA-256 910dcbe4b31f3d98d5179dca3b988611bb4b0cf9bc9e0ae8f23e411719544f1c
Pinning the fingerprint is what stops a forged endorsement carrying its own root.

Implemented in tools/release-verify.py --verify-signature (--root-cert tools/trust/GCE-cc-tcb-root_1.crt);
needs the `cryptography` package. Target image built 2026-07-31T09:52:02Z, cl 957008435, snp+tdx
(matches [[gce-bucket-contents]]). Full writeup: work/lane6/notes/endorsement-signature.md. This is
lane6's work (release/baseline infra: substitution ledger, tools/fddiff.py, release-verify.py).
