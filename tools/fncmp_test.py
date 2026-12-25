#!/usr/bin/env python3
"""fncmp_test.py [snap]: regression-fixture suite for tools/fncmp.py.

Encodes today's measurement traps with their KNOWN-CORRECT answers on tip 60467f5335, so fncmp must
reproduce them before any lane relies on it. Run: `python3 -I tools/fncmp_test.py`. Exit 0 = all pass.

Each fixture is (module, fn, check) where check asserts on fncmp's output. The traps covered:
- EmulateFallbackShim: +0x0 on this tip (G252); the OLD tooling chained to a false +0x0 while the
  real pre-G252 was -0x2 -- fncmp must independently bound it.
- InstallQemuFwCfgTables: +0x2, bounded by BlobCompare's OWN prologue (NOT chained through the tiny
  comparator stubs, which is how clusterdrift dumped a cluster delta onto the wrong row).
- ReadFileToNewBuffer: -0x4, where clusterdrift mis-brackets the FallbackEmulation cluster.
- FindBootCsvWithinDirectory: -0xe, resolvable only via the call-target anchor (ambiguous prologue).
- ParseCsv +0x0 / CompareCsv +0x10: the +0x0-vs--0x13 and -0x8-vs-+0x10 base contradictions, settled
  on this tip (held patches merged in G249/G250).
- GetBootInfo: EXACT (byte-for-byte after relocation) -- the behaviour-reconstructed function.
- byte-identical / commutative-no-op reads EXACT (varbeam's sim lied here): OpenFile is byte-exact.
- same-shape twins must NOT be conflated: Pkcs7GetSigners (BaseCryptLib, 0x116b2) and
  PvUefiPkcs7GetSigners (PvUefiLib, 0x7194) resolve to DISTINCT correct image addresses.
- tiny/chained-neighbour and cold-block-adjacent bounds read a correct delta, not a swept one.
- the whole adversarial set from work/lane6/notes/claims-audit.md.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = sys.argv[1] if len(sys.argv) > 1 else "clang-llvmorg-24-init-211-g4584a648-1"


def run(mod, fn):
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "fncmp.py"), mod, fn, SNAP],
                       capture_output=True, text=True)
    return r.stdout + r.stderr


def delta(out):
    m = re.search(r"OWN-SIZE DELTA: ([-+]0x[0-9a-f]+)", out)
    return m.group(1) if m else None


def verdict(out):
    m = re.search(r"VERDICT: (\w+)", out)
    return m.group(1) if m else None


def image_start(out):
    m = re.search(r"image start: 0x([0-9a-f]+)", out)
    return int(m.group(1), 16) if m else None


# (module, fn, expected own-size delta or None, expected verdict, extra predicate(out)->bool|None)
FIXTURES = [
    # the five priority cases (claims-audit) + GetBootInfo
    ("BdsDxe", "GetBootInfo", "+0x0", "EXACT",
     lambda o: "not chained" in o),                       # cold-block-adjacent, behaviour-exact
    ("BdsDxe", "ReadFileToNewBuffer", "-0x4", "DIFF", None),       # clusterdrift mis-brackets
    ("BdsDxe", "FindBootCsvWithinDirectory", "-0xe", "DIFF",
     lambda o: "call-target anchor" in o),                # ambiguous prologue -> caller anchor
    # CompareCsv is byte-exact since G255 (was +0x10 DIFF at 60467f5335); EmulateFallbackShim byte-exact
    # since G257 (was +0x0 DIFF). Updated to the current merged tip (21fa17098e) known-correct answers.
    ("BdsDxe", "CompareCsvTargetToBootLoader", "+0x0", "EXACT", None),
    ("BdsDxe", "ParseCsvAndAddBootOption", "+0x0", "DIFF", None),  # +0x0, not the dossier's -0x13
    ("BdsDxe", "EmulateFallbackShim", "+0x0", "EXACT", None),      # byte-exact (G257), not chained
    ("QemuFwCfgAcpiPlatform", "InstallQemuFwCfgTables", "+0x2", "DIFF",
     lambda o: "bounded by next fn's own prologue, not chained" in o
               and re.search(r"next BlobCompare: 0x[0-9a-f]+ \(unique", o) is not None),
    ("QemuFwCfgAcpiPlatform", "ApplyPcdWindowOverrides", "+0x0", "DIFF", None),
    ("SecurityStubDxe", "PvUefiPkcs7GetSigners", "+0xf", "DIFF", None),  # +0xf since G256 (size-query path; was +0x0)
    ("SecurityStubDxe", "IsCertHashFoundInDbx", "+0x4", "DIFF", None),
    ("TdxDxe", "TdxDxeEntryPoint", "+0x0", "DIFF", None),  # size-exact since G254 (was +0x2)
    # byte-identical / commutative-no-op reads EXACT (sim-based tools lied)
    ("BdsDxe", "OpenFile", "+0x0", "EXACT", None),
    # tiny/chained-neighbour stub resolves to a clean delta
    ("QemuFwCfgAcpiPlatform", "BlobCompare", "+0x0", "EXACT", None),
    # same-shape twin not conflated: resolves to its OWN image address
    ("SecurityStubDxe", "Pkcs7GetSigners", "+0x0", "EXACT",
     lambda o: image_start(o) == 0x116b2),
    # the surviving half of the PvUefiQuery/XenGetInfoHOB twin: resolves to 0x1793d, its caller
    # (XenDetected) confirms it, and called-ness AGREES -- the identity gate that reported PvUefiQuery
    # ABSENT (uncalled build fn resolving to this called image slot) before R0 removed it in G248.
    ("BdsDxe", "XenGetInfoHOB", "+0x0", "EXACT",
     lambda o: image_start(o) == 0x1793d and "called-ness agrees" in o),
    # v3 feature 1 -- offset-table re-align: a lea to a 4-aligned self-relative jump table whose base is
    # shifted by differing leading .rodata padding (built `00 cc`, image `00 cc cc cc`). The body is +0x0
    # byte-exact; fncmp follows the table from the biased lea target, confirms the entries are the same
    # table relocated (consistent delta == base shift), and reads EXACT with a NOTE. Was DIFF pre-v3.
    ("BdsDxe", "HiiGetStringEx", "+0x0", "EXACT",
     lambda o: "lea target shifted" in o and "offset table is the same table relocated" in o),
    ("BdsDxe", "BmGetControllerName", "+0x0", "EXACT", lambda o: "lea target shifted" in o),
    ("QemuFwCfgAcpiPlatform", "InstallCloudHvTablesTdx", "+0x0", "EXACT", lambda o: "lea target shifted" in o),
    # v3 bounding-artifact fixes:
    # JumpToKernel -- a byte-identical LoadLinuxLib asm stub whose next fn (FallbackEmulationEnabled)
    # resolves PAST its own successor (StrCaseCmp): non-monotonic next -> unreliable end bound. Must be
    # UNRESOLVED, never a false -0x76 delta.
    ("BdsDxe", "JumpToKernel", None, "UNRESOLVED",
     lambda o: "non-monotonic" in o and "next-fn mis-resolved" in o),
    # PvUefiX509GetTbsCert -- next fn (PvUefiRequestInPlace) resolves +0x20 late (tiny-twin prologue),
    # overspilling the window past X509's terminal ret. The body matches built exactly, so v3 trims the
    # trailing next-fn instructions and reads EXACT (+0x0) with an overspill NOTE. Was a false -0x20.
    ("SecurityStubDxe", "PvUefiX509GetTbsCert", "+0x0", "EXACT",
     lambda o: "overspill" in o and "terminal ret" in o),
    # v3 feature 2 -- position-between-neighbours: a crypt twin whose prologue matches 2 image sites
    # (ambiguous, no unique caller) resolves by lying strictly between its two independently-resolved
    # map neighbours. Was UNRESOLVED pre-v3. (Runs where BOTH neighbours are ambiguous stay UNRESOLVED.)
    ("SecurityStubDxe", "SHA384_Init", "+0x0", "EXACT",
     lambda o: "position between resolved neighbours" in o),
]
# NOTE on the PvUefiQuery-absent trap: at 60467f5335 R0 (G248) has removed PvUefiQueryFallbackEmulation
# from our build, so build and image agree (both only have XenGetInfoHOB) and the absent case is no
# longer live here. It is covered historically by tools/presence.py (which found the over-emission) and,
# in fncmp, by the IDENTITY gate: an UNCALLED build function whose prologue resolves to a CALLED image
# slot (or vice versa) prints "IDENTITY MISMATCH ... ABSENT". The twin fixtures above exercise both the
# non-conflation (distinct addresses) and the called-ness-agreement branch of that gate.


def main():
    npass = nfail = 0
    # twin cross-check: the two same-shape Pkcs7 functions must resolve to DIFFERENT image addresses
    a = image_start(run("SecurityStubDxe", "Pkcs7GetSigners"))
    b = image_start(run("SecurityStubDxe", "PvUefiPkcs7GetSigners"))
    twin_ok = (a is not None and b is not None and a != b)
    print(f"[{'PASS' if twin_ok else 'FAIL'}] twin non-conflation: Pkcs7GetSigners@{a and hex(a)} != "
          f"PvUefiPkcs7GetSigners@{b and hex(b)}")
    npass += twin_ok
    nfail += not twin_ok

    for mod, fn, exp_d, exp_v, extra in FIXTURES:
        out = run(mod, fn)
        d, v = delta(out), verdict(out)
        ok = (exp_d is None or d == exp_d) and (exp_v is None or v == exp_v)
        if ok and extra is not None:
            ok = bool(extra(out))
        print(f"[{'PASS' if ok else 'FAIL'}] {mod}/{fn}: delta={d} verdict={v}"
              + ("" if ok else f"  (expected delta={exp_d} verdict={exp_v}"
                 + ("" if extra is None else " + extra predicate") + ")"))
        if not ok and not os.environ.get("QUIET"):
            for line in out.splitlines()[:8]:
                print("      | " + line)
        npass += ok
        nfail += not ok

    print(f"\n{npass} passed, {nfail} failed")
    sys.exit(1 if nfail else 0)


if __name__ == "__main__":
    main()
