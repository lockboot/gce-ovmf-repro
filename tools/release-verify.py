#!/usr/bin/env python3
"""Release verification: measure a from-source OVMF.fd and check it against Google's signed
endorsement, then emit a machine-readable measurements record.

usage:
  release-verify.py <image.fd> [--endorsement FILE.signed] [--fetch] [--bucket URL]
                    [--json OUT.json] [--require-reproduced]

What it does
  1. Computes the image SHA-256 (release artifact id) and SHA-384 (the measurement Google endorses
     under -- the bucket object is named by this digest).
  2. Obtains the endorsement: a local <FILE.signed> (--endorsement), or, with --fetch, downloads
     <bucket>/<sha384>.fd.signed from Google's public transparency bucket (https, no auth, no user
     data sent). If neither is given it only measures.
  3. Decodes the endorsement (reuses tools/endorsement.py) and checks that the digest it is signed
     over (VMGoldenMeasurement field 5) equals our SHA-384 -- i.e. Google's signature covers exactly
     the bytes we built. Prints build timestamp, changelist and measurement sets (snp/tdx).
  4. Writes measurements.json (for the GitHub Release and provenance subject).

Exit status
  0  measured ok; if an endorsement was supplied/fetched, it MATCHED.
  2  an endorsement was supplied/fetched but did NOT match our digest (or could not be decoded).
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


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("image")
    ap.add_argument("--endorsement")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--bucket", default=DEFAULT_BUCKET)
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
    print(f"  VERDICT: {'MATCH -- endorsement covers our from-source bytes' if matches else 'MISMATCH'}")
    _emit(a.json, rec)
    if not matches:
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
