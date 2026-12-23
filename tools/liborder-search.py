#!/usr/bin/env python3
"""Search SEV-cluster library [LibraryClasses] dependency-list variants for a link-order fix.

Hypothesis (lane1/user): Google feeds the same Kahn sort DIFFERENT INPUTS -- its copies of the
SEV-cluster libraries declare different [LibraryClasses] lists. For each single-change variant
(drop one dep) of a candidate INF, regenerate every module's static_library_files.lst via
`make genmake` and score with genorder:
  - HARD invariant: every IDENTICAL module's .lst must be byte-unchanged from baseline.
  - progress: blocked modules' .lst (restricted to the libs in their target order) should move
    toward the target order (LCS distance down).
Accept only variants that keep the invariant AND reduce total blocked distance. Candidates still
need a real build + full compare (a dropped dep that code actually calls will fail to link).

usage: tools/liborder-search.py [--apply "INF::drop::Class"]   (one variant, leaves it applied)
       tools/liborder-search.py sweep                           (enumerate single drops, report)
Run from work/<lane>.  Reads scratch refs if present, else regenerates.
"""
import os, re, subprocess, sys, json

ROOT = os.getcwd()
S = "/tmp/claude-1000/s/507496892044/scratchpad"
BLOCKED = "ConPlatformDxe DriverHealthManagerDxe Shell IoMmuDxe FvbServicesRuntimeDxe SecMain " \
          "Tcg2ConfigPei Tcg2PlatformPei TpmMmioSevDecryptPei QemuFwCfgAcpiPlatform TdTcg2Dxe PeiCore".split()

def sh(cmd):
    return subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True)

def genmake():
    r = sh("make genmake")
    return r.returncode == 0

def order_all():
    r = sh("python3 tools/genorder.py all")
    d = {}
    for ln in r.stdout.splitlines():
        if ":" in ln:
            m, _, rest = ln.partition(":")
            d[m.strip()] = rest.split()
    return d

def lcs(a, b):
    # length of longest common subsequence
    n, m = len(a), len(b)
    dp = [0]*(m+1)
    for i in range(n):
        prev = 0
        for j in range(m):
            cur = dp[j+1]
            dp[j+1] = prev+1 if a[i] == b[j] else max(dp[j+1], dp[j])
            prev = cur
    return dp[m]

def load_targets():
    t = {}
    for ln in open(f"{S}/targets.txt"):
        m = re.match(r"(\S+) target order: (.*)", ln)
        if m:
            t[m[1]] = m[2].split()
    return t

def blocked_distance(order, targets):
    # sum over blocked modules of (len(target) - LCS(our_lst restricted to target libs, target))
    total = 0
    per = {}
    for mod, tgt in targets.items():
        ours = [x for x in order.get(mod, []) if x in set(tgt)]
        d = len(tgt) - lcs(ours, tgt)
        per[mod] = d
        total += d
    return total, per

def parse_inf_classes(path):
    out = []
    sec = ""
    for raw in open(path, errors="replace"):
        line = raw.split("#", 1)[0].strip()
        if not line: continue
        if line.startswith("["):
            sec = line.strip("[]").lower(); continue
        if sec.startswith("libraryclasses"):
            out.append(line.split("|")[0].strip())
    return out

def apply_drop(inf, cls):
    """Comment out the line declaring class `cls` in inf's [LibraryClasses]. Returns original text."""
    orig = open(inf, newline="").read()
    # match a line whose first token (before | or whitespace/comment) is cls, inside LibraryClasses
    lines = orig.splitlines(keepends=True)
    sec = ""; done = False
    for i, raw in enumerate(lines):
        s = raw.split("#", 1)[0].strip()
        if s.startswith("["): sec = s.strip("[]").lower(); continue
        if sec.startswith("libraryclasses") and s.split("|")[0].strip() == cls:
            lines[i] = "# SEARCH-DROP " + raw
            done = True
            break
    if done:
        open(inf, "w", newline="").write("".join(lines))
    return orig if done else None

def apply_move_front(inf, cls):
    """Move the [LibraryClasses] line declaring `cls` to the front of that section."""
    orig = open(inf, newline="").read()
    lines = orig.splitlines(keepends=True)
    sec = ""; hdr = None; tgt = None
    for i, raw in enumerate(lines):
        s = raw.split("#", 1)[0].strip()
        if s.startswith("["):
            sec = s.strip("[]").lower()
            if sec.startswith("libraryclasses"): hdr = i
            continue
        if sec.startswith("libraryclasses") and s.split("|")[0].strip() == cls and tgt is None:
            tgt = i
    if hdr is None or tgt is None or tgt == hdr + 1:
        return None
    line = lines.pop(tgt)
    lines.insert(hdr + 1, line)
    open(inf, "w", newline="").write("".join(lines))
    return orig

def main():
    targets = load_targets()
    base = order_all()
    base_dist, base_per = blocked_distance(base, targets)
    identical = set(x.strip() for x in open(f"{S}/identical.txt"))
    print(f"baseline blocked distance = {base_dist}  per-module: "
          + " ".join(f"{m}:{d}" for m, d in base_per.items() if d))

    # candidate INFs (our SEV/SVSM backports; upstream MdePkg/UefiCpuPkg cluster libs left alone)
    cand_infs = []
    for rel in ["OvmfPkg/Library/BaseMemEncryptSevLib/DxeMemEncryptSevLib.inf",
                "OvmfPkg/Library/BaseMemEncryptSevLib/SecMemEncryptSevLib.inf",
                "OvmfPkg/Library/BaseMemEncryptSevLib/PeiMemEncryptSevLib.inf",
                "OvmfPkg/Library/CcExitLib/CcExitLib.inf",
                "OvmfPkg/Library/CcExitLib/SecCcExitLib.inf",
                "OvmfPkg/Library/AmdSvsmLib/AmdSvsmLib.inf",
                "MdePkg/Library/BaseIoLibIntrinsic/BaseIoLibIntrinsicSev.inf"]:
        p = os.path.join(ROOT, "edk2", rel)
        if os.path.exists(p): cand_infs.append((rel, p))

    if len(sys.argv) >= 2 and sys.argv[1] == "sweep":
        results = []
        for rel, p in cand_infs:
            for cls in parse_inf_classes(p):
                orig = apply_drop(p, cls)
                if orig is None: continue
                ok = genmake()
                if ok:
                    o = order_all()
                    changed = sorted(m for m in identical if m in o and o[m] != base.get(m))
                    dist, per = blocked_distance(o, targets)
                else:
                    changed, dist = ["GENMAKE-FAIL"], base_dist
                open(p, "w", newline="").write(orig)   # revert
                tag = f"{os.path.basename(rel)} drop {cls}"
                flag = "CANDIDATE" if (ok and not changed and dist < base_dist) else ""
                results.append((dist, len(changed), tag, flag))
                print(f"  {tag:55} dist={dist:+4d} (base {base_dist}) identical-changed={len(changed)} {flag}")
        genmake()  # restore baseline .lst
        print("\nCANDIDATES (invariant kept + distance down):")
        for dist, nch, tag, flag in sorted(results):
            if flag: print(f"  {tag:55} dist={dist} (base {base_dist})")
        print("(none)" if not any(f for *_, f in results) else "")

    if len(sys.argv) >= 2 and sys.argv[1] == "reorder":
        results = []
        for rel, p in cand_infs:
            for cls in parse_inf_classes(p):
                orig = apply_move_front(p, cls)
                if orig is None: continue
                ok = genmake()
                if ok:
                    o = order_all()
                    changed = sorted(m for m in identical if m in o and o[m] != base.get(m))
                    dist, per = blocked_distance(o, targets)
                else:
                    changed, dist = ["GENMAKE-FAIL"], base_dist
                open(p, "w", newline="").write(orig)
                tag = f"{os.path.basename(rel)} move-front {cls}"
                flag = "CANDIDATE" if (ok and not changed and dist < base_dist) else ""
                print(f"  {tag:55} dist={dist:+4d} (base {base_dist}) identical-changed={len(changed)} {flag}")
                results.append((dist, len(changed), tag, flag))
        genmake()
        print("\nCANDIDATES:", "\n".join(f"  {t} dist={d}" for d, n, t, f in sorted(results) if f) or "(none)")

if __name__ == "__main__":
    main()
