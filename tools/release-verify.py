#!/usr/bin/env python3
"""Release verification: measure a from-source OVMF.fd and check it against Google's signed
endorsement, then emit a machine-readable measurements record.

usage:
  release-verify.py <image.fd> [--endorsement FILE.signed] [--fetch] [--bucket URL]
                    [--verify-signature] [--root-cert FILE] [--json OUT.json] [--require-reproduced]

What it does
  1. Computes the image SHA-256 (release artifact id) and SHA-384 (the measurement Google endorses
     under -- the bucket object is named by this digest).
  2. Obtains the endorsement: a local <FILE.signed> (--endorsement), or, with --fetch, downloads
     <bucket>/<sha384>.fd.signed from Google's public transparency bucket (https, no auth, no user
     data sent). If neither is given it only measures.
  3. Decodes the endorsement (reuses tools/endorsement.py) and checks that the digest it is signed
     over (VMGoldenMeasurement field 5) equals our SHA-384 -- i.e. Google's signature covers exactly
     the bytes we built. Prints build timestamp, changelist and measurement sets (snp/tdx).
  4. With --verify-signature (needs `cryptography`): the full cryptographic gate --
       - the signer certificate (CN=GCE-uefi-signer, O=Google) chains to Google's Confidential
         Computing TCB root (CN=GCE-cc-tcb-root), and that root's cert SHA-256 equals the pinned
         trust anchor below (so a forged endorsement carrying its own root is rejected);
       - the root is self-signed and the signer cert is signed by it (RSA-PSS);
       - the endorsement signature (RSA-4096 PSS / SHA-256) verifies over the golden-measurement
         bytes with the signer's key;
       - the signer cert's validity window covers the endorsement build time;
       - our SHA-384 equals the signed golden digest.
     The root can be supplied with --root-cert (e.g. the file from pki.goog); otherwise the root
     embedded in the endorsement is used but is trusted ONLY if it matches the pin.
  5. Writes measurements.json (for the GitHub Release and provenance subject).

Exit status
  0  measured ok; if an endorsement was supplied/fetched, it MATCHED (and, with --verify-signature,
     the signature verified).
  2  an endorsement was supplied/fetched but did NOT match our digest / did not decode / (with
     --verify-signature) failed signature or trust-anchor verification.
  3  --require-reproduced was set and no endorsement exists for our digest (not yet byte-identical).
This tool never publishes Google's bytes; it only reads digests and the public endorsement blob.
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import endorsement as endo  # noqa: E402  (reuse its protobuf decode)

DEFAULT_BUCKET = "https://storage.googleapis.com/gce_tcb_integrity/ovmf_x64_csm"

# Trust anchor (out-of-band): Google's Compute Engine Confidential Computing TCB root CA, published
# at https://pki.goog/cloud_integrity/GCE-cc-tcb-root_1.crt (Google Cloud "Verify a Confidential VM
# instance's firmware" names this root as the trust anchor). Verified 2026-12-25 that the root
# embedded in the TDX endorsement is byte-identical to the pki.goog cert. Pin the full-cert SHA-256
# so the chain is anchored to Google's real root, not to whatever root a blob carries.
ROOT_CERT_SHA256 = "e876bc6978bf4f3da445f98a0a82363c8c0bae5a1fc033c6df65846a6cb0f18c"
ROOT_SPKI_SHA256 = "910dcbe4b31f3d98d5179dca3b988611bb4b0cf9bc9e0ae8f23e411719544f1c"
ROOT_URL = "https://pki.goog/cloud_integrity/GCE-cc-tcb-root_1.crt"


def decode_endorsement(blob):
    """Return {sha384, built, cl, commit, measurements} from a .fd.signed blob, or raise."""
    import datetime
    g = endo.fields(endo.fields(blob)[1])
    ts = endo.fields(g[1]).get(1, 0) if isinstance(g.get(1), bytes) else 0
    return {
        "sha384": g[5].hex() if isinstance(g.get(5), bytes) else None,
        "built": datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cl": g.get(2) if not isinstance(g.get(2), bytes) else None,
        "commit": g[3].hex() if isinstance(g.get(3), bytes) and g[3] else None,
        "measurements": "+".join(n for f, n in ((7, "snp"), (8, "tdx")) if f in g) or None,
    }


def _pss_for(cert):
    """PSS padding matching a cert's RSASSA-PSS signature (salt = digest length, as issued)."""
    from cryptography.hazmat.primitives.asymmetric import padding
    return padding.PSS(mgf=padding.MGF1(cert.signature_hash_algorithm),
                       salt_length=padding.PSS.DIGEST_LENGTH)


def verify_signature(blob, sha384, root_cert_bytes=None):
    """Full cryptographic gate. Returns a dict of booleans + overall 'verified'. Raises on a hard
    trust failure (untrusted root, bad signature) so the caller can exit non-zero."""
    import warnings
    warnings.filterwarnings("ignore", category=UserWarning)  # x509 country-name cosmetic warning
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    top = endo.fields(blob)
    golden_raw, sig = top[1], top[2]
    g = endo.fields(golden_raw)
    signer = x509.load_der_x509_certificate(g[4])
    embedded_root = x509.load_pem_x509_certificate(g[6])
    signed_sha384 = g[5].hex() if isinstance(g.get(5), bytes) else None

    if root_cert_bytes is not None:
        try:
            root = x509.load_pem_x509_certificate(root_cert_bytes)
        except ValueError:
            root = x509.load_der_x509_certificate(root_cert_bytes)
    else:
        root = embedded_root

    root_der = root.public_bytes(serialization.Encoding.DER)
    root_fp = hashlib.sha256(root_der).hexdigest()
    trusted = (root_fp == ROOT_CERT_SHA256)
    if not trusted:
        raise SystemExit(f"UNTRUSTED ROOT: cert SHA-256 {root_fp} != pinned {ROOT_CERT_SHA256}")

    # root self-signed
    root.public_key().verify(root.signature, root.tbs_certificate_bytes, _pss_for(root),
                             root.signature_hash_algorithm)
    # signer issued by root
    root.public_key().verify(signer.signature, signer.tbs_certificate_bytes, _pss_for(signer),
                             signer.signature_hash_algorithm)
    # endorsement signature over the golden measurement (RSA-4096 PSS / SHA-256, salt = digest)
    signer.public_key().verify(
        sig, golden_raw,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size),
        hashes.SHA256())
    # signer validity covers the endorsement build time
    ts = endo.fields(g[1]).get(1, 0) if isinstance(g.get(1), bytes) else 0
    import datetime
    utc = datetime.timezone.utc
    when = datetime.datetime.fromtimestamp(ts, utc)
    in_window = (signer.not_valid_before.replace(tzinfo=utc) <= when
                 <= signer.not_valid_after.replace(tzinfo=utc))
    digest_ok = (signed_sha384 == sha384)
    return {
        "root_cn": root.subject.rfc4514_string(),
        "root_cert_sha256": root_fp,
        "root_trusted": True,
        "signer_cn": signer.subject.rfc4514_string(),
        "chain_ok": True,
        "endorsement_sig_ok": True,
        "signer_validity_ok": bool(in_window),
        "digest_matches": digest_ok,
        "verified": bool(in_window and digest_ok),
    }


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("image")
    ap.add_argument("--endorsement")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--bucket", default=DEFAULT_BUCKET)
    ap.add_argument("--verify-signature", action="store_true")
    ap.add_argument("--root-cert", help="trust anchor PEM/DER (e.g. from pki.goog); checked against the pin")
    ap.add_argument("--json")
    ap.add_argument("--require-reproduced", action="store_true")
    a = ap.parse_args()

    data = open(a.image, "rb").read()
    sha256 = hashlib.sha256(data).hexdigest()
    sha384 = hashlib.sha384(data).hexdigest()
    print(f"image   {a.image} ({len(data)} bytes)")
    print(f"sha256  {sha256}")
    print(f"sha384  {sha384}")

    rec = {"image": os.path.basename(a.image), "size": len(data),
           "sha256": sha256, "sha384": sha384, "endorsement": None, "reproduced": None}

    blob = None
    source = None
    if a.endorsement:
        blob, source = open(a.endorsement, "rb").read(), a.endorsement
    elif a.fetch:
        url = f"{a.bucket}/{sha384}.fd.signed"
        source = url
        try:
            with urllib.request.urlopen(url, timeout=30) as r:  # public bucket, no auth
                blob = r.read()
        except Exception as e:  # 404 = no endorsement for this digest (not yet byte-identical)
            print(f"endorsement: none at {url} ({e.__class__.__name__}: {e})")
            rec["reproduced"] = False
            _emit(a.json, rec)
            sys.exit(3 if a.require_reproduced else 0)

    if blob is None:
        print("endorsement: not requested (measure-only)")
        _emit(a.json, rec)
        return

    try:
        d = decode_endorsement(blob)
    except Exception as e:
        print(f"endorsement: present but NOT decodable ({e.__class__.__name__}: {e})")
        rec["endorsement"] = {"source": source, "decodable": False}
        _emit(a.json, rec)
        sys.exit(2)

    matches = (d["sha384"] == sha384)
    d.update({"source": source, "decodable": True, "matches": matches})
    rec["endorsement"] = d
    rec["reproduced"] = matches
    print(f"endorsement: {source}")
    print(f"  signed digest {d['sha384']}")
    print(f"  built {d['built']} cl {d['cl']} measurements {d['measurements']}")
    print(f"  digest VERDICT: {'MATCH -- endorsement covers our from-source bytes' if matches else 'MISMATCH'}")

    sig_fail = False
    if a.verify_signature:
        root_bytes = open(a.root_cert, "rb").read() if a.root_cert else None
        try:
            sv = verify_signature(blob, sha384, root_bytes)
            d["signature"] = sv
            print(f"  signature: root {sv['root_cn']} (pinned), signer {sv['signer_cn']}")
            print(f"  signature: chain OK, endorsement RSA-PSS/SHA-256 OK, "
                  f"validity {'OK' if sv['signer_validity_ok'] else 'OUT-OF-WINDOW'}")
            print(f"  signature VERDICT: {'VERIFIED' if sv['verified'] else 'FAILED'}")
            if not sv["verified"]:
                sig_fail = True
            rec["reproduced"] = matches and sv["verified"]
        except Exception as e:  # pinned-root mismatch, bad signature, or malformed cert/blob
            d["signature"] = {"verified": False, "error": f"{e.__class__.__name__}: {e}"}
            print(f"  signature VERDICT: FAILED ({e.__class__.__name__}: {e})")
            sig_fail = True
            rec["reproduced"] = False

    _emit(a.json, rec)
    if not matches or sig_fail:
        sys.exit(2)


def _emit(path, rec):
    s = json.dumps(rec, indent=2)
    if path:
        open(path, "w").write(s + "\n")
        print(f"wrote {path}")
    else:
        print(s)


if __name__ == "__main__":
    main()
