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
- two SYNTHETIC traps, planted in a temp copy of SecurityStubDxe so they survive later fixes:
  wrong-callee (a byte-identical call landing on a different function at the same address -- the
  AllocatePages/AllocateRuntimePages miss) and wrong-field (a rip reference to the right .bss global at
  the wrong offset -- the Pkcs7 inline-asm +4 miss). Both read EXACT before the fncmp fix.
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
    # ReadFileToNewBuffer (-0x4, clusterdrift mis-bracketed it) and FindBootCsvWithinDirectory (-0xe,
    # resolvable only via the call-target anchor) are byte-exact since G267 via the inline-asm sibling,
    # where the bodies are named *Asm (the original names are inline wrappers). Built from the faithful
    # C they are -0x4 / -0xe again.
    ("BdsDxe", "ReadFileToNewBufferAsm", "+0x0", "EXACT", None),
    ("BdsDxe", "FindBootCsvWithinDirectoryAsm", "+0x0", "EXACT", None),
    # CompareCsv is byte-exact since G255 (was +0x10 DIFF at 60467f5335); EmulateFallbackShim byte-exact
    # since G257 (was +0x0 DIFF). Updated to the current merged tip (21fa17098e) known-correct answers.
    ("BdsDxe", "CompareCsvTargetToBootLoader", "+0x0", "EXACT", None),
    ("BdsDxe", "ParseCsvAndAddBootOptionAsm", "+0x0", "EXACT", None),  # G267 asm sibling (faithful C: +0x0 DIFF)
    ("BdsDxe", "EmulateFallbackShim", "+0x0", "EXACT", None),      # byte-exact (G257), not chained
    # byte-exact since G268 (inline-asm sibling, ours); built from the faithful C it is +0x2 DIFF. Still
    # bounded by BlobCompare's OWN prologue, never chained through the tiny comparator stubs.
    ("QemuFwCfgAcpiPlatform", "InstallQemuFwCfgTables", "+0x0", "EXACT",
     lambda o: "bounded by next fn's own prologue, not chained" in o
               and re.search(r"next BlobCompare: 0x[0-9a-f]+ \(unique", o) is not None),
    ("QemuFwCfgAcpiPlatform", "ApplyPcdWindowOverrides", "+0x0", "EXACT", None),  # byte-exact since G259
    # byte-exact since G265 via the inline-asm siblings (ours); built from the faithful C they are +0xf/+0x4
    ("SecurityStubDxe", "PvUefiPkcs7GetSigners", "+0x0", "EXACT", None),
    ("SecurityStubDxe", "IsCertHashFoundInDbx", "+0x0", "EXACT", None),
    ("TdxDxe", "TdxDxeEntryPoint", "+0x0", "EXACT", None),  # byte-exact since G260 (TdxDxe IDENTICAL)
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
    # (The two BdsDxe cases, HiiGetStringEx and BmGetControllerName, no longer hit the padding shift since
    # BdsDxe is IDENTICAL (G266/G267); they stay as plain EXACT checks. InstallCloudHvTablesTdx below
    # still exercises the re-align.)
    ("BdsDxe", "HiiGetStringEx", "+0x0", "EXACT", None),
    ("BdsDxe", "BmGetControllerName", "+0x0", "EXACT", None),
    # Since G268 every module is IDENTICAL, so no live case of the offset-table re-align remains (it is
    # kept in fncmp for future releases); this stays as a plain EXACT check.
    ("QemuFwCfgAcpiPlatform", "InstallCloudHvTablesTdx", "+0x0", "EXACT", None),
    # v3 bounding-artifact fixes:
    # JumpToKernel -- was a byte-identical LoadLinuxLib asm stub whose next fn (FallbackEmulationEnabled)
    # resolved PAST its own successor, so fncmp had to read UNRESOLVED (never a false -0x76). Since G261
    # (StrCaseCmp moved) its next fn is StrCaseCmp, which resolves cleanly: the trap is no longer live and
    # the stub reads EXACT, bounded by StrCaseCmp's own prologue.
    ("BdsDxe", "JumpToKernel", "+0x0", "EXACT",
     lambda o: re.search(r"next StrCaseCmp: 0x[0-9a-f]+ \(unique", o) is not None),
    # PvUefiX509GetTbsCert -- its next fn used to be PvUefiRequestInPlace, which resolved +0x20 late
    # (tiny-twin prologue) and overspilled the window; v3 trimmed it and read EXACT with an overspill NOTE
    # (was a false -0x20). Since G263 its next fn is PvUefiIsConfidential, as in the image, and the window
    # is clean; it must stay EXACT at the image address 0x7462.
    ("SecurityStubDxe", "PvUefiX509GetTbsCert", "+0x0", "EXACT",
     lambda o: image_start(o) == 0x7462),
    # v3 feature 2 -- position-between-neighbours: a crypt twin whose prologue matches 2 image sites
    # (ambiguous, no unique caller) resolves by lying strictly between its two independently-resolved
    # map neighbours. Was UNRESOLVED pre-v3. (Runs where BOTH neighbours are ambiguous stay UNRESOLVED.)
    # Since the callee-identity fix (masked call targets in a prologue are verified, not just masked) its
    # prologue is unique on its own; either way it must land on 0x76e0.
    ("SecurityStubDxe", "SHA384_Init", "+0x0", "EXACT",
     lambda o: image_start(o) == 0x76e0),
]
# NOTE on the PvUefiQuery-absent trap: at 60467f5335 R0 (G248) has removed PvUefiQueryFallbackEmulation
# from our build, so build and image agree (both only have XenGetInfoHOB) and the absent case is no
# longer live here. It is covered historically by tools/presence.py (which found the over-emission) and,
# in fncmp, by the IDENTITY gate: an UNCALLED build function whose prologue resolves to a CALLED image
# slot (or vice versa) prints "IDENTITY MISMATCH ... ABSENT". The twin fixtures above exercise both the
# non-conflation (distinct addresses) and the called-ness-agreement branch of that gate.


def _synth(tag, patch):
    """A throwaway copy of SecurityStubDxe's snapshot files under a temp dir (fncmp reads out/<snap>
    relative to its CWD) with ONE planted defect applied by patch(built_efi: bytearray, built_s: list,
    map_path) -> fn_name | None. Returns (tmpdir, fn) or (None, reason)."""
    import shutil
    import tempfile
    src = f"out/{SNAP}"
    rel = ["SecurityStubDxe.efi", "SecurityStubDxe.map", "diff/SecurityStubDxe.built.s",
           "diff/SecurityStubDxe.tgt.s", "diff/tgt/SecurityStubDxe.efi"]
    if not all(os.path.exists(f"{src}/{r}") for r in rel):
        return None, "run `make asmdiff MOD=SecurityStubDxe` first"
    tmp = tempfile.mkdtemp(prefix=f"fncmp-{tag}-")
    for r in rel:
        os.makedirs(os.path.dirname(f"{tmp}/{src}/{r}"), exist_ok=True)
        shutil.copy(f"{src}/{r}", f"{tmp}/{src}/{r}")
    efi = bytearray(open(f"{tmp}/{src}/SecurityStubDxe.efi", "rb").read())
    s_lines = open(f"{tmp}/{src}/diff/SecurityStubDxe.built.s").read().split("\n")
    fn = patch(efi, s_lines, f"{tmp}/{src}/SecurityStubDxe.map")
    open(f"{tmp}/{src}/SecurityStubDxe.efi", "wb").write(efi)
    open(f"{tmp}/{src}/diff/SecurityStubDxe.built.s", "w").write("\n".join(s_lines))
    os.utime(f"{tmp}/{src}/diff/SecurityStubDxe.built.s")      # .s newer than .efi: no staleness warning
    return tmp, fn


def _fncmp():
    import importlib.util
    spec = importlib.util.spec_from_file_location("fncmp", os.path.join(HERE, "fncmp.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _map_sym(map_path, name):
    for ln in open(map_path):
        f = ln.split()
        if len(f) == 5 and f[4] == name and f[3] == "1":
            return int(f[0], 16), int(f[2], 16)
    return None


def plant_wrong_callee(efi, s_lines, map_path):
    """Blind spot 1 (lookalike callee): make the BUILT AllocatePool push memory type 6 instead of 4, so
    it is a different function from the image's AllocatePool at the same address. Its callers keep
    byte-identical `call` instructions; fncmp must still report the caller (GetVariable2) DIFF, because
    the call lands on a different function in the image. Old fncmp: EXACT (identical bytes skipped)."""
    fc = _fncmp()
    a, _ = _map_sym(map_path, "AllocatePool")
    o = fc.ga.file_off(bytes(efi), a)
    i = efi.find(b"\x6a\x04", o, o + 8)
    assert i >= 0, "AllocatePool push $0x4 not found"
    efi[i + 1] = 0x06
    return "GetVariable2"


def plant_wrong_field(efi, s_lines, map_path):
    """Blind spot 2 (same global, wrong offset): move ONE rip reference to mRequestWrapper 4 bytes lower
    inside PvUefiInitRequest (the Pkcs7 inline-asm bug lane3 found: every field offset 4 low). The data
    is zero-filled .bss on both sides, so a content comparison can't see it; fncmp must report DIFF via
    the per-global offset census. Old fncmp: EXACT."""
    import re as _re
    import struct
    fc = _fncmp()
    w, wsz = _map_sym(map_path, "mRequestWrapper")
    f0, fsz = _map_sym(map_path, "PvUefiInitRequest")
    pe = bytes(efi)
    for n, ln in enumerate(s_lines):
        m = _re.match(r"^\s*([0-9a-f]+):\s+(.*)$", ln)
        if not m or not (f0 <= int(m[1], 16) < f0 + fsz):
            continue
        md = _re.search(r"(-?0x[0-9a-f]+)\(%rip\)", m[2])
        if not md:
            continue
        nxt = next(int(x.split(":")[0], 16) for x in s_lines[n + 1:] if _re.match(r"^\s*[0-9a-f]+:", x))
        addr, disp = int(m[1], 16), int(md[1], 16)
        if not (w + 4 <= nxt + disp < w + wsz):
            continue
        o = fc.ga.file_off(pe, addr)
        raw = struct.pack("<i", disp)
        j = efi.find(raw, o, o + (nxt - addr))
        if j < 0:
            continue
        efi[j:j + 4] = struct.pack("<i", disp - 4)
        new = f"-0x{-(disp - 4):x}" if disp - 4 < 0 else f"0x{disp - 4:x}"
        s_lines[n] = ln.replace(md[1] + "(%rip)", new + "(%rip)")
        return "PvUefiInitRequest"
    raise AssertionError("no mRequestWrapper field reference in PvUefiInitRequest")


SYNTH = [
    # (tag, planter, expected verdict, reason substring)
    ("wrong-callee", plant_wrong_callee, "DIFF", "callee-identity"),
    ("wrong-field", plant_wrong_field, "DIFF", "data-offset:mRequestWrapper"),
]


def main():
    npass = nfail = 0
    import shutil
    for tag, planter, exp_v, why in SYNTH:
        tmp, fn = _synth(tag, planter)
        if tmp is None:
            print(f"[FAIL] synthetic {tag}: {fn}")
            nfail += 1
            continue
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "fncmp.py"), "SecurityStubDxe", fn, SNAP],
                           capture_output=True, text=True, cwd=tmp)
        out = r.stdout + r.stderr
        ok = verdict(out) == exp_v and why in out
        print(f"[{'PASS' if ok else 'FAIL'}] synthetic {tag}: SecurityStubDxe/{fn} verdict={verdict(out)}"
              + ("" if ok else f"  (expected {exp_v} with '{why}')"))
        if not ok and not os.environ.get("QUIET"):
            for line in out.splitlines()[:10]:
                print("      | " + line)
        npass += ok
        nfail += not ok
        shutil.rmtree(tmp, ignore_errors=True)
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
