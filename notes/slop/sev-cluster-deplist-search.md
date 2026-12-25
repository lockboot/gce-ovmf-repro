# SEV-cluster library-order search (dep-list variants) -- result: dead end

User/lane1 avenue: Google feeds the same Kahn sort DIFFERENT INPUTS, i.e. its SEV-cluster library
INFs declare different [LibraryClasses] lists. Harness: tools/liborder-search.py (genmake + genorder
over all 121 modules per variant; HARD invariant = every IDENTICAL module's .lst byte-unchanged;
score = sum over 12 blocked modules of LCS distance of our .lst (restricted to target libs) to the
target order). Baseline blocked distance = 133 (ConPlatformDxe 1, DriverHealthManagerDxe 1, Shell 5,
IoMmuDxe 3, FvbServicesRuntimeDxe 27, SecMain 27, Tcg2ConfigPei 14, Tcg2PlatformPei 3,
TpmMmioSevDecryptPei 1, QemuFwCfgAcpiPlatform 26, TdTcg2Dxe 6, PeiCore 19).

Candidate INFs (our SEV/SVSM backports): DxeMemEncryptSevLib, Sec/PeiMemEncryptSevLib, CcExitLib,
SecCcExitLib, AmdSvsmLib, BaseIoLibIntrinsicSev. (Upstream MdePkg/UefiCpuPkg cluster libs --
BaseXApicX2ApicLib, BaseUefiCpuLib, BaseCpuLib, BaseCacheMaintenanceLib -- left alone; not our choice.)

Single-DROP sweep (41 variants): NO candidate. Every drop either left distance at 133 (no-op dep,
0 identical changed) or raised it / broke identical modules. Notables: dropping CcExitLib's
LocalApicLib, DxeMemEncryptSevLib's CcExitLib/AmdSvsmLib, or CcExitLib's MemEncryptSevLib all break
7-8 identical modules and/or raise distance. (Also CcExitLib->LocalApicLib is a REAL edge:
CcExitVcHandler.c:128 calls GetLocalApicBaseAddress(), so it could not be dropped anyway.)

REORDER (move-to-front) sweep (~40 variants): NO candidate. Same pattern.

CONSISTENCY CHECK (decisive): 8 IDENTICAL modules link the SEV cluster
(BootScriptExecutorDxe, Ip4Dxe, PciHostBridgeDxe, QemuKernelLoaderFsDxe, QemuRamfbDxe, SmbiosDxe,
SmbiosPlatformDxe, UefiPxeBcDxe) and are byte-identical to the image with the CURRENT cluster deps.
If the image's cluster [LibraryClasses] differed, their link order/bytes would differ -> they would
not be identical. So the image's cluster dep-lists MATCH ours. The dep-list-difference hypothesis is
refuted.

Why the blocked modules still differ (not dep-list): the small-distance ones (ConPlatformDxe,
DriverHealthManagerDxe distance 1) are the edge-locked TdxLib/BaseIoLibIntrinsicSev swap (IoLib
consumes TdxLib; the sort fixes their relative order; not reorderable). The large ones (Fvb 27,
SecMain 27, QemuFwCfg 26) are heavier emergent-order reorders. No single dep change reduced ANY
blocked distance, so 2-change combinations of (non-promising) singles are not worth the blowup, and
ADDs are speculative with the premise refuted.

CONCLUSION: the SEV-cluster dep-list avenue is a dead end. Combined with the earlier BaseTools-version
(ruled out), module-INF reorder, UefiBootManagerLib reorder, drop-PvUefiLib-edge, extra-constructor,
and single-extra-edge results, the library-order wall is final for these ~12 all-code-matching
modules. They remain functionally equivalent (all code present, size often exact); only .text layout
order differs.
