#!/usr/bin/env python3
"""relink.py -- re-run only the final LTO link of one module with a controlled
input composition, to test the hypothesis that link-input order/grouping (not
source) drives the remaining byte differences under -flto.

Phase 1 (this version): REPRODUCE. Capture the module's exact final link +
GenFw commands via `make -n` inside the build container, re-run them verbatim
to a sandbox path, and verify the resulting .efi is byte-identical to the
normal build. This proves the harness before we start permuting inputs.

Usage:
  tools/relink.py <ModuleName>                 # reproduce, compare to our build
  tools/relink.py <ModuleName> --show          # just print the captured link cmd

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


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    mod = sys.argv[1]
    show = "--show" in sys.argv[2:]
    mk = container_vars()
    mkfile = find_module_makefile(mod)
    mkfile_dir = mkfile.parent
    cmds = capture_link_cmds(mk, mod, mkfile_dir)
    link_lines = [ln.strip() for ln in cmds.splitlines()
                  if ("/clang" in ln and ".dll" in ln) or "GenFw" in ln or "objcopy" in ln.lower()]
    if show or not link_lines:
        print("# captured recipe lines:")
        print("\n".join(link_lines) if link_lines else "(none -- target up to date? try touching a .lib dep)")
        return
    print(f"captured {len(link_lines)} recipe lines for {mod}")

    # --- REPRODUCE: re-run link + strip + GenFw to a sandbox, compare to our .efi ---
    ws = mk["WS"]
    rel = mkfile_dir.relative_to(EDK2)
    real_dll = f"{ws}/{rel}/DEBUG/{mod}.dll"
    real_efi = f"{ws}/{rel}/OUTPUT/{mod}.efi"
    real_debug = f"{ws}/{rel}/DEBUG/{mod}.debug"
    sand_c = f"/repro/out/relink/{mod}"           # in-container
    sand_dll = f"{sand_c}/{mod}.dll"
    sand_efi = f"{sand_c}/{mod}.efi"
    sand_debug = f"{sand_c}/{mod}.debug"
    link = next(l for l in link_lines if "/clang" in l and ".dll" in l)
    strip = next(l for l in link_lines if "objcopy" in l.lower() and "strip" in l.lower())
    dbglink = next((l for l in link_lines if "add-gnu-debuglink" in l), None)
    genfw = next(l for l in link_lines if "GenFw" in l)
    def redir(c):
        return (c.replace(real_dll, sand_dll).replace(real_efi, sand_efi)
                 .replace(real_debug, sand_debug))
    # Makefile order: link, cp .dll->.debug (PRE-strip), strip .dll, add debuglink
    # (CRC over .debug), GenFw. The .dll is path-independent (the LTO output); only
    # GenFw's codeview entry embeds the .dll path, so .dll is the primary compare.
    steps = [redir(link)]
    if dbglink:
        steps.append(f"cp {sand_dll} {sand_debug}")
    steps.append(redir(strip))
    if dbglink:
        steps.append(redir(dbglink))
    steps.append(redir(genfw))
    script = (
        ". ./edksetup.sh BaseTools >/dev/null 2>&1 && "
        f"mkdir -p {sand_c} && cd {ws}/{rel} && "
        + " && ".join(steps)
    )
    r = docker_run(mk, script)
    if r.returncode != 0:
        print("RELINK FAILED:\n" + (r.stderr[-2000:] or r.stdout[-2000:]))
        return
    host_dll = ROOT / "out" / "relink" / mod / f"{mod}.dll"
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
