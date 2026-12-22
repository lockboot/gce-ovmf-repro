#!/usr/bin/env python3
"""Run edk2 `build` with the baseline overrides applied at the point GenFds starts.

usage (inside the build container, after edksetup.sh):
    baseline-build.py <target.fd> <from-source OVMF.fd> <Build/.../X64 dir> <report.txt> -- <build args>

`build ... fds` re-runs CreateCodeFile on the platform, which regenerates every module's .depex and
the PCD drivers' *PcdDataBase.raw, so overrides written before `build` starts are lost. This wrapper
imports BaseTools' build.py, wraps its GenFdsApi so that tools/baseline-override.py runs right before
GenFds (after all regeneration), and makes GenFds take a module's VFR/UNI offset table from
<Name>.vfruni (the target's section) when present, instead of deriving it from our .map file.
Everything else is stock BaseTools.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def install_hooks(override_args):
    import build as bb  # BaseTools/Source/Python/build/build.py (its dir is on sys.path)
    from GenFds.FfsInfStatement import FfsInfStatement

    orig_api = bb.GenFdsApi

    def genfds_api(*a, **kw):
        subprocess.run([sys.executable, "-I", os.path.join(HERE, "baseline-override.py")] + override_args,
                       check=True)
        return orig_api(*a, **kw)

    bb.GenFdsApi = genfds_api

    orig_vfr = FfsInfStatement._FfsInfStatement__GetBuildOutputMapFileVfrUniInfo
    uni_guid = bytes.fromhex("e0c51389f633864d9bf143ef89fc0666")

    def vfr_info(self, names):
        path = os.path.join(self.EfiOutputPath, self.BaseName + ".vfruni")
        if not os.path.exists(path):
            return orig_vfr(self, names)
        b = open(path, "rb").read()
        # __GenUniVfrOffsetFile writes the UNI GUID for items whose name contains "Strings", else the
        # VFR GUID, followed by the offset packed from the hex string.
        return [("Strings" if b[i:i + 16] == uni_guid else "Vfr", "%x" % int.from_bytes(b[i + 16:i + 24], "little"))
                for i in range(0, len(b), 24)]

    FfsInfStatement._FfsInfStatement__GetBuildOutputMapFileVfrUniInfo = vfr_info
    return bb


def main():
    if "--" not in sys.argv or sys.argv.index("--") != 5:
        sys.exit(__doc__)
    override_args = sys.argv[1:5]
    sys.argv = ["build"] + sys.argv[6:]
    py = os.path.join(os.environ["EDK_TOOLS_PATH"], "Source", "Python")
    sys.path[:0] = [os.path.join(py, "build"), py]  # build.py imports its siblings (buildoptions, ...)
    os.environ["PYTHONPATH"] = py  # for spawned worker processes, as the BinWrappers/build script does
    import multiprocessing as mp
    try:
        mp.set_start_method("spawn")
    except RuntimeError:
        pass
    bb = install_hooks(override_args)
    r = bb.Main()
    sys.exit(1 if r < 0 or r > 127 else r)


if __name__ == "__main__":
    main()
