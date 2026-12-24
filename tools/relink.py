#!/usr/bin/env python3
"""relink.py -- re-run only the final LTO link of one module with a controlled
input composition, to test the hypothesis that link-input order/grouping (not
source) drives the remaining byte differences under -flto.

Phase 1 (this version): REPRODUCE. Capture the module's exact final link +
GenFw commands via `make -n` inside the build container, re-run them verbatim
to a sandbox path, and verify the resulting .efi is byte-identical to the
normal build. This proves the harness before we start permuting inputs.

Phase 2 (reorder experiment): relink with a CUSTOM static_library_files.lst
(e.g. one archive moved to the front) to a sandbox .dll, run GenFw to a sandbox
.efi, and compare that .efi against the TARGET module extracted from the image
.fd. The only expected residual between a correctly-ordered sandbox .efi and the
target is the input .dll PATH embedded in the codeview debug entry (a small,
localized diff), because GenFw reads the sandbox .dll path, not Google's Blaze
path. So if a reorder is right, ndiff-vs-target collapses from its baseline
toward that small residual. This is sandbox-only -- it never touches the module
Build tree -- so it needs no backup/restore. A winning reorder is then confirmed
the real way: make the INF/.lst change and `make build` + `make compare`.

Usage:
  tools/relink.py <ModuleName>                 # reproduce, compare to our build
  tools/relink.py <ModuleName> --show          # just print the captured link cmd
  tools/relink.py <ModuleName> --front A[,B..]  # move lib archive(s) A.. to the
                                                # front of the .lst; relink +
                                                # GenFw to sandbox; compare the
                                                # baseline order AND the reordered
                                                # order against the target .efi
  tools/relink.py <ModuleName> --lst FILE       # use an explicit .lst (one lib
                                                # path per line) instead of --front

Run from the workspace root (work/laneN). Reads SNAP/WS/IMAGE from ./Makefile.
The module Build tree is bind-mounted into the container at $WS; host paths are
edk2/Build/... which equal $WS/Build/... inside the container.
"""
import os, re, sys, subprocess, shlex, tempfile, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent   # work/laneN
EDK2 = ROOT / "edk2"


def mkvar(name):
    """Read a simple VAR := / VAR ?= assignment from ./Makefile."""
    txt = (ROOT / "Makefile").read_text()
    m = re.search(rf"^{re.escape(name)}\s*[:?]?=\s*(.*)$", txt, re.M)
    return m.group(1).strip() if m else None


def resolve(val, mk):
    """Expand $(shell id -u/-g) and $(VAR) against the Makefile vars dict."""
    for _ in range(10):
        m = re.search(r"\$\(shell\s+([^)]+)\)", val)
        if m:
            out = subprocess.run(m.group(1), shell=True, capture_output=True, text=True).stdout.strip()
            val = val[:m.start()] + out + val[m.end():]
            continue
        m = re.search(r"\$\((\w+)\)", val)
        if m:
            val = val[:m.start()] + mk.get(m.group(1), "") + val[m.end():]
            continue
        break
    return val


def container_vars():
    txt = (ROOT / "Makefile").read_text()
    mk = {}
    for name in ("SNAP", "WS", "IMAGE", "BUILD_HASH", "CLANG_BIN"):
        m = re.search(rf"^{re.escape(name)}\s*[:?]?=\s*(.*)$", txt, re.M)
        if m:
            mk[name] = m.group(1).strip()
    # resolve WS (depends on BUILD_HASH)
    for k in list(mk):
        mk[k] = resolve(mk[k], mk)
    return mk


def dll_sections(path, names):
    """Return [(file_offset, size), ...] for the named sections of an ELF via objdump -h."""
    out = subprocess.run(["objdump", "-h", str(path)], capture_output=True, text=True).stdout
    res = []
    for ln in out.splitlines():
        f = ln.split()
        # format: Idx Name Size VMA LMA FileOff Algn
        if len(f) >= 7 and f[1] in names:
            try:
                res.append((int(f[5], 16), int(f[2], 16)))
            except ValueError:
                pass
    return res


def pe_where(pe, off):
    """Name of the PE32+/TE section containing file offset `off` ('hdr' if none)."""
    import struct
    try:
        if pe[:2] == b"MZ":
            e = struct.unpack_from("<I", pe, 0x3C)[0]
            nsec, optsz = struct.unpack_from("<HxxxxxxxxxxxxH", pe, e + 6)
            base = e + 24 + optsz
        elif pe[:2] == b"VZ":
            nsec, base = pe[4], 40
        else:
            return "?"
        for i in range(nsec):
            name, _vs, _va, rs, ro = struct.unpack_from("<8sIIII", pe, base + 40 * i)
            if ro <= off < ro + rs:
                return name.rstrip(b"\0").decode(errors="replace")
    except Exception:
        pass
    return "hdr"


def efi_diff(a_path, b_path):
    """Raw byte diff between two PE files: (ndiff, first_off, section_of_first)."""
    a, b = a_path.read_bytes(), b_path.read_bytes()
    n = min(len(a), len(b))
    first = None
    ndiff = abs(len(a) - len(b))
    for i in range(n):
        if a[i] != b[i]:
            ndiff += 1
            if first is None:
                first = i
    return ndiff, first, (pe_where(a, first) if first is not None else "-")


def extract_target(mk_unused, mod, dest_dir):
    """Extract the target module .efi from the image .fd into dest_dir; return its path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tgt_fd = ROOT / "images" / "gce-ovmf-tdx-624ac419.fd"
    subprocess.run(
        ["python3", "-I", str(ROOT / "tools" / "extract-modules.py"),
         str(tgt_fd), str(dest_dir), mod],
        capture_output=True, text=True)
    hits = sorted(dest_dir.glob(f"{mod}*.efi"))
    return hits[0] if hits else None


def read_lst(mkfile_dir):
    """The module's real static_library_files.lst as a list of in-container lib paths."""
    p = mkfile_dir / "OUTPUT" / "static_library_files.lst"
    return [ln.strip() for ln in p.read_text().splitlines() if ln.strip()]


def reorder_front(lines, fronts):
    """Return lines with the archives whose basename stem is in `fronts` moved to
    the front, preserving the requested order; the rest keep their order."""
    want = list(fronts)
    picked = []
    for name in want:
        for ln in lines:
            if pathlib.PurePosixPath(ln).stem == name and ln not in picked:
                picked.append(ln)
                break
        else:
            sys.exit(f"--front: no archive named {name}.lib in the .lst")
    rest = [ln for ln in lines if ln not in picked]
    return picked + rest


def find_module_makefile(mod):
    hits = list(EDK2.glob(f"Build/OvmfX64/DEBUG_CLANGDWARF/X64/**/{mod}/{mod}/GNUmakefile"))
    if not hits:
        sys.exit(f"no GNUmakefile for module {mod} under Build/")
    return hits[0]


def docker_run(mk, script):
    """Run a bash script inside the build container with the same mounts as `make`."""
    uid = subprocess.run("id -u", shell=True, capture_output=True, text=True).stdout.strip()
    gid = subprocess.run("id -g", shell=True, capture_output=True, text=True).stdout.strip()
    ws = mk["WS"]
    cmd = [
        "docker", "run", "--rm", "-u", f"{uid}:{gid}",
        "-v", f"{EDK2}:{ws}", "-v", f"{ROOT}:/repro", "-w", ws,
        "--mount", f"type=bind,src={ROOT}/toolchains/{mk['SNAP']},dst=/opt/clang,readonly",
        "-e", f"WORKSPACE={ws}", "-e", "CLANG_BIN=/opt/clang/bin/", "-e", "HOME=/tmp",
        "-e", "NASM_PREFIX=/opt/nasm/bin/", "-e", "IASL_PREFIX=/opt/iasl/bin/",
        "-e", "SOURCE_DATE_EPOCH=1736499600", mk["IMAGE"], "bash", "-c", script,
    ]
    return subprocess.run(cmd, capture_output=True, text=True)


def capture_link_cmds(mk, mod, mkfile_dir):
    """make -n the module's .efi target to capture the exact link/objcopy/GenFw recipe."""
    ws = mk["WS"]
    rel = mkfile_dir.relative_to(EDK2)   # Build/.../Mod/Mod
    script = (
        ". ./edksetup.sh BaseTools >/dev/null 2>&1 && "
        f"cd {ws}/{rel} && "
        # -n prints without running; -W pretends the static-lib list changed so
        # the link + GenFw recipe prints even though the .efi is up to date.
        f"make -n -W {ws}/{rel}/OUTPUT/static_library_files.lst "
        f"-f GNUmakefile {ws}/{rel}/OUTPUT/{mod}.efi 2>/dev/null"
    )
    r = docker_run(mk, script)
    return r.stdout


def sandbox_relink(mk, mod, mkfile_dir, link_lines, tag, custom_lst_lines=None):
    """Run link+strip+dbglink+GenFw to a sandbox subdir <tag>, optionally with a
    custom .lst. Returns (host_dll, host_efi) paths (may not exist on failure)."""
    ws = mk["WS"]
    rel = mkfile_dir.relative_to(EDK2)
    real_dll = f"{ws}/{rel}/DEBUG/{mod}.dll"
    real_efi = f"{ws}/{rel}/OUTPUT/{mod}.efi"
    real_debug = f"{ws}/{rel}/DEBUG/{mod}.debug"
    real_map = f"{ws}/{rel}/DEBUG/{mod}.map"
    real_lst = f"{ws}/{rel}/OUTPUT/static_library_files.lst"
    sand_c = f"/repro/out/relink/{mod}/{tag}"          # in-container
    sand_dll, sand_efi, sand_debug = f"{sand_c}/{mod}.dll", f"{sand_c}/{mod}.efi", f"{sand_c}/{mod}.debug"
    sand_map = f"{sand_c}/{mod}.map"
    sand_lst = f"{sand_c}/static_library_files.lst"
    link = next(l for l in link_lines if "/clang" in l and ".dll" in l)
    strip = next(l for l in link_lines if "objcopy" in l.lower() and "strip" in l.lower())
    dbglink = next((l for l in link_lines if "add-gnu-debuglink" in l), None)
    genfw = next(l for l in link_lines if "GenFw" in l)

    def redir(c):
        c = (c.replace(real_dll, sand_dll).replace(real_efi, sand_efi)
              .replace(real_debug, sand_debug).replace(real_map, sand_map))
        if custom_lst_lines is not None:
            c = c.replace(f"@{real_lst}", f"@{sand_lst}")
        return c

    pre = [f"mkdir -p {sand_c}"]
    if custom_lst_lines is not None:
        # write the custom .lst inside the container (paths are in-container $WS paths)
        body = "\\n".join(custom_lst_lines)
        pre.append(f"printf '%b' '{body}\\n' > {sand_lst}")
    if _LDSUB is not None and ".dll" in link:
        link = link.replace(_LDSUB[0], _LDSUB[1])
    steps = pre + [redir(link)]
    if dbglink:
        steps.append(f"cp {sand_dll} {sand_debug}")
    steps.append(redir(strip))
    if dbglink:
        steps.append(redir(dbglink))
    steps.append(redir(genfw))
    script = (". ./edksetup.sh BaseTools >/dev/null 2>&1 && "
              f"cd {ws}/{rel} && " + " && ".join(steps))
    r = docker_run(mk, script)
    host = ROOT / "out" / "relink" / mod / tag
    if r.returncode != 0:
        print(f"[{tag}] RELINK FAILED:\n" + (r.stderr[-1500:] or r.stdout[-1500:]))
    return host / f"{mod}.dll", host / f"{mod}.efi"


_LDSUB = None


def main():
    global _LDSUB
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    mod = sys.argv[1]
    args = sys.argv[2:]
    show = "--show" in args
    if "--ldreplace" in args:
        i = args.index("--ldreplace")
        _LDSUB = (args[i + 1], args[i + 2])
    fronts = None
    if "--front" in args:
        fronts = args[args.index("--front") + 1].split(",")
    explicit_lst = args[args.index("--lst") + 1] if "--lst" in args else None

    mk = container_vars()
    mkfile = find_module_makefile(mod)
    mkfile_dir = mkfile.parent
    rel = mkfile_dir.relative_to(EDK2)
    cmds = capture_link_cmds(mk, mod, mkfile_dir)
    link_lines = [ln.strip() for ln in cmds.splitlines()
                  if ("/clang" in ln and ".dll" in ln) or "GenFw" in ln or "objcopy" in ln.lower()]
    if show or not link_lines:
        print("# captured recipe lines:")
        print("\n".join(link_lines) if link_lines else "(none -- target up to date? try touching a .lib dep)")
        return
    print(f"captured {len(link_lines)} recipe lines for {mod}")

    # ---- REORDER EXPERIMENT: baseline-order and reordered sandbox .efi vs target ----
    if fronts is not None or explicit_lst is not None:
        base_lines = read_lst(mkfile_dir)
        if explicit_lst is not None:
            new_lines = [ln.strip() for ln in pathlib.Path(explicit_lst).read_text().splitlines() if ln.strip()]
            label = f"--lst {explicit_lst}"
        else:
            new_lines = reorder_front(base_lines, fronts)
            label = f"--front {','.join(fronts)}"
        tgt = extract_target(mk, mod, ROOT / "out" / "relink" / mod / "target")
        if not tgt:
            print("could not extract target module from the image .fd"); return
        # baseline: same original .lst through the sandbox pipeline (captures the
        # embedded-path residual so the comparison is apples-to-apples).
        _, base_efi = sandbox_relink(mk, mod, mkfile_dir, link_lines, "base",
                                     custom_lst_lines=base_lines)
        _, reord_efi = sandbox_relink(mk, mod, mkfile_dir, link_lines, "reorder",
                                      custom_lst_lines=new_lines)
        print(f"\nmodule {mod}: reorder experiment [{label}]")
        for name, efi in (("baseline order", base_efi), ("reordered    ", reord_efi)):
            if not efi.exists():
                print(f"  {name}: (no sandbox .efi)"); continue
            nd, first, sec = efi_diff(efi, tgt)
            fo = f"first=0x{first:x} ({sec})" if first is not None else "identical"
            print(f"  {name} vs target: ndiff={nd:<7} {fo}")
        print("  (a correct order collapses ndiff toward the small embedded-.dll-path residual)")
        return

    # ---- LINK-FLAG EXPERIMENT: baseline vs flag-substituted link, both vs target ----
    if _LDSUB is not None:
        tgt = extract_target(mk, mod, ROOT / "out" / "relink" / mod / "target")
        if not tgt:
            print("could not extract target module from the image .fd"); return
        base_lines = read_lst(mkfile_dir)
        saved = _LDSUB
        globals()["_LDSUB"] = None
        _, base_efi = sandbox_relink(mk, mod, mkfile_dir, link_lines, "base",
                                     custom_lst_lines=base_lines)
        globals()["_LDSUB"] = saved
        _, sub_efi = sandbox_relink(mk, mod, mkfile_dir, link_lines, "ldrep",
                                    custom_lst_lines=base_lines)
        print(f"\nmodule {mod}: link-flag experiment [{saved[0]} -> {saved[1]}]")
        for name, efi in (("baseline   ", base_efi), ("substituted", sub_efi)):
            if not efi.exists():
                print(f"  {name}: (no sandbox .efi)"); continue
            nd, first, sec = efi_diff(efi, tgt)
            fo = f"first=0x{first:x} ({sec})" if first is not None else "identical"
            print(f"  {name} vs target: ndiff={nd:<7} {fo}")
        return

    # ---- REPRODUCE: re-run the captured recipe to a sandbox, compare to our .dll ----
    host_dll, _ = sandbox_relink(mk, mod, mkfile_dir, link_lines, "repro")
    ref_dll = EDK2 / rel / "DEBUG" / f"{mod}.dll"
    if not host_dll.exists():
        print("reproduce: no sandbox .dll produced"); return
    a, b = bytearray(host_dll.read_bytes()), bytearray(ref_dll.read_bytes())
    # mask the .gnu_debuglink section (its trailing CRC32 is over the .debug file,
    # a build-fidelity checksum unrelated to LTO code/data order).
    for off, size in dll_sections(ref_dll, {".gnu_debuglink"}):
        for buf in (a, b):
            buf[off:off + size] = b"\0" * min(size, max(0, len(buf) - off))
    raw = sum(1 for i in range(min(len(a), len(b))) if a[i] != b[i]) + abs(len(a) - len(b))
    print(f"reproduce (PRIMARY .dll, LTO content, .gnu_debuglink masked): "
          f"{'BYTE-IDENTICAL' if raw == 0 else f'DIFFERS ({raw} bytes)'}")


if __name__ == "__main__":
    main()
