#!/usr/bin/env python3
"""Decode a GCE firmware endorsement (<sha384>.fd.signed from gs://gce_tcb_integrity/ovmf_x64_csm/).

usage: endorsement.py FILE.signed...

Prints the build timestamp, Google's internal changelist number, the firmware SHA-384 the
endorsement is keyed by, and which measurement sets (SEV-SNP, TDX) it carries. Raw protobuf
decode, no schema needed: VMLaunchEndorsement{1: serialized VMGoldenMeasurement, 2: signature},
VMGoldenMeasurement{1: timestamp, 2: cl_spec, 3: commit (empty in every published image so far),
4: signer cert, 5: SHA-384, 6: CA bundle, 7: SEV-SNP, 8: TDX}.
"""
import datetime
import sys


def varint(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def fields(b):
    i, out = 0, {}
    while i < len(b):
        k, i = varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = varint(b, i)
        elif w == 2:
            n, i = varint(b, i)
            v, i = b[i:i + n], i + n
        elif w == 1:
            v, i = b[i:i + 8], i + 8
        elif w == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f"unsupported wire type {w}")
        out.setdefault(f, v)
    return out


def main():
    for path in sys.argv[1:]:
        try:
            g = fields(fields(open(path, "rb").read())[1])
            ts = fields(g[1]).get(1, 0) if isinstance(g.get(1), bytes) else 0
            when = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            commit = g[3].hex() if isinstance(g.get(3), bytes) and g[3] else "-"
            digest = g[5].hex() if isinstance(g.get(5), bytes) else "?"
            sets = "+".join(n for f, n in ((7, "snp"), (8, "tdx")) if f in g) or "-"
            print(f"{path}: built {when} cl {g.get(2, '-')} commit {commit} measurements {sets} sha384 {digest}")
        except (ValueError, KeyError, IndexError) as e:
            print(f"{path}: not decodable ({type(e).__name__})")


if __name__ == "__main__":
    main()
