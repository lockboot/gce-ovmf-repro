# TdTcg2Dxe: missing DxeAcpiTimerLib dependency chain (+145 closure)

gapaudit TdTcg2Dxe: tgt 11646 / built 11513, closure net +145, ProcessLibraryConstructorList +25
(one extra library constructor, ASSERT_RETURN_ERROR'd). Module OWN code matches (own net ~0), so
the image does NOT call timer functions from TdTcg2Dxe's own code -- the +145 is pure library
closure the image links and we don't.

Missing functions (by ASSERT __FILE__ string in the unattributed target gaps):
- DxeAcpiTimerLib.c  (t:0x36ea, 67 insns)  AcpiTimerLibConstructor: detects PCI host bridge
  (device IDs 0x1237 i440FX / 0x29c0 Q35 / 0xd57) to locate the ACPI PM base; HOB read
  'PlatformInfoHob is not found.' Behavior = STOCK OvmfPkg DxeAcpiTimerLib (no GCE change seen).
- PciExpressLib.c + PciCf8Lib.c  (t:0x2fa4, 67 insns)  PCI config read/write (pulled by AcpiTimerLib
  to read the PM base register).
- IoLib.c  (t:0x3ed, 41 insns)  MMIO/IO helpers.
- ProcessLibraryConstructorList +25: the AcpiTimerLibConstructor call.
Together these are the transitive dependency tree of ONE added TimerLib instance = DxeAcpiTimerLib.

Separate (NOT the timer chain): t:0xacb 'Failed call TDCALL_TDINFO. %llx' is TdxLib's TD-info init
(TDCALL leaf 1 -> GPAW -> 1<<(GPAW-1) shared/address mask, lazy flag). We link TdxLib; this is a
placement/version diff, track separately.

Root: our DSC resolves TimerLib->DxeAcpiTimerLib for DXE (OvmfPkgX64.dsc:398+), so if TdTcg2Dxe
linked TimerLib it would get the same instance. It doesn't -- our PerformanceLib is
BasePerformanceLibNull (no TimerLib), and TdTcg2Dxe.inf [LibraryClasses] has no TimerLib consumer.
The image's TdTcg2Dxe links a TimerLib CONSUMER we lack.

OPEN: which consumer pulls TimerLib in the image? Not the module's own code (own net 0). Candidates
among its libs: a real PerformanceLib (ours is Null), a TimerLib-using TpmMeasurementLib/HashLib/
ReportStatusCodeLib instance, or a GCE-added direct TimerLib edge in TdTcg2Dxe.inf. Pin by finding
the target function that calls GetPerformanceCounter/GetTimeInNanoSecond (its caller = the consumer),
or compare our resolved lib set to the image's. Fix is then to add that edge/instance; the libs
themselves (DxeAcpiTimerLib/PciExpressLib/PciCf8Lib/IoLib) already exist in-tree (stock), so likely
no source reconstruction -- just the right dependency.

## Build test: TimerLib edge (added TimerLib to TdTcg2Dxe.inf, live tip bf3c46f3ba)

Result: the edge SUPPLIES the missing timer code correctly, but does NOT flip TdTcg2Dxe to
IDENTICAL -- a separate pre-existing crypto over-emission blocks it.

Size arithmetic (target 53504 fixed):
  baseline (no edge):  built 52800 (-704)   ndiff 49765
  with TimerLib edge:  built 54336 (+832)   ndiff 50542
The edge added ~1536 bytes = exactly the target's DxeAcpiTimerLib/PciExpressLib/PciCf8Lib/IoLib tree.
gapaudit multiset t-only 229 -> 0 (all target code now present); NO timer function is over-
represented, so the edge adds the right code, not too much. AcpiTimerLibConstructor present at
b:0x8040.

Residual (two SEPARATE issues, neither is the timer edge):
1. ~832 B over-emission of SHA512/BoringSsl crypto: BCM_sha512_init, Sha512HashInit, Sha512Update,
   Sha512HashFinal, Sha512Final... all "no target match" (HashInstanceLibSha512.lib / BoringSslLib.lib
   / BaseCryptLibBoringSsl.lib). G62 ("GCE adds SHA-512"). Pre-existing in baseline (baseline -704 =
   -1536 missing timer + ~832 crypto over). The image's SHA-512 is implemented/linked differently
   (fewer BoringSsl SHA512 functions). NOT mine -- crypto-lib owner.
2. ProcessLibraryConstructorList: appending TimerLib last likely calls AcpiTimerLibConstructor at the
   wrong position vs the target's list -> constructor-list bytes differ (gapaudit shows it -25 now,
   flipped from +25). Edge POSITION / the real consumer X determines this (lane1's point).

Conclusion: the TimerLib edge is the correct missing-code reconstruction but NOT sufficient for byte
identity. Byte identity needs (a) the crypto over-emission resolved (different owner) and (b) the
constructor order matched. ndiff rose only from relayout (correct code shifts positions). Edge left
UNCOMMITTED in the worktree pending lane1's decision.

## ConfigAccess-ctor over-emission root: GCE constructor-less DxePciLibI440FxQ35 (SHARED)

InitializeConfigAccessMethod (in our ctor list, absent from the image per lane4) is the CONSTRUCTOR
of OvmfPkg DxePciLibI440FxQ35 (our DXE PciLib, pulled by DxeAcpiTimerLib).
- Stock/master DxePciLibI440FxQ35 (both have it; NOT an upstream change): constructor caches
  mRunningOnQ35 = (PcdGet16(PcdOvmfHostBridgePciDevId)==Q35); read/write dispatch
  `mRunningOnQ35 ? PciExpressReadN : PciCf8ReadN`.
- Target: NO constructor; the PciLib read/write function dispatches INLINE per call -- it calls a
  helper (0x2c39, CcProbe-or-similar) and checks the address (cmpq $0x10000000 ECAM base), with
  BOTH PciExpressLib.c and PciCf8Lib.c asserts in one function. So Google's DxePciLibI440FxQ35 is a
  constructor-less, inline-dispatch variant (likely CC-aware: force ECAM on a CC guest to avoid
  CF8 port-IO VM exits -- to confirm).

Impact: DxePciLibI440FxQ35 is the DSC's DXE PciLib for ALL DXE drivers. A constructor-less GCE
variant removes InitializeConfigAccessMethod from EVERY DXE consumer's ProcessLibraryConstructorList
and changes their PCI read/write code -- so this likely blocks byte-identity in many DXE modules,
not just TdTcg2Dxe. lane1's DSC component-override test does NOT fit: no stock constructor-less dual
(Cf8+Express) PciLib exists; this is a GCE source reconstruction of DxePciLibI440FxQ35, shared, its
own ledger entry, coordinate before changing.

## CORRECTION (consistency check): DxePciLibI440FxQ35 is STOCK; no PciLib/ConfigAccess issue

lane1's consistency check REFUTES the shared-variant claim above (my 3rd mis-call today).
- Byte-IDENTICAL DXE modules that link DxePciLibI440FxQ35 (QemuVideoDxe, PciHostBridgeDxe) DO contain
  InitializeConfigAccessMethod -> Google's DxePciLibI440FxQ35 is STOCK (constructor present).
- In TdTcg2Dxe (post-G90), gapaudit shows NO Pci/ConfigAccess function over-represented or in any gap:
  InitializeConfigAccessMethod @0x7076 (stock: PcdGet16 host-bridge devid == Q35 -> mRunningOnQ35)
  and all AcpiTimer/PciExpress/PciCf8/IoLib code are MATCHED. The G90 timer edge correctly supplies
  the stock PciLib. There is NO ConfigAccess over-emission and NO PciLib override needed. My earlier
  (c) "extra ConfigAccess ctor the image lacks" was a conflation of lane4's PvUefiLib statement --
  withdrawn. The DxePciLibI440FxQ35-is-a-GCE-variant section above is WRONG; kept for the record.

## TdTcg2Dxe reduces to ONE issue: SHA-512 over-emission (b)

The ONLY over-emission is SHA-512/BoringSsl (all "no target match"): BCM_sha512_init(40),
Sha512HashInit(28), Sha512Update(21), Sha512HashFinal(19), Sha512Final(15)... and the
ProcessLibraryConstructorList -25 is the extra HashInstanceLibSha512Constructor (part of the same
SHA over-emission, NOT a general emergent-order problem). Note: the SHA-384 wrappers (Sha384Hash*)
are MATCHED (not over-represented), so the target HAS SHA-384 but lacks our distinct SHA-512 wrapper
set -> likely the image shares one SHA-384/512 implementation (BoringSSL shares the sha512 core;
SHA-384 = SHA-512 with different IV/truncation) while we register two separate HashInstanceLibs
(HashInstanceLibSha384 + HashInstanceLibSha512, G62) that duplicate the wrappers + the core. Next:
decode the target's SHA function set to see the exact sharing, then match it.
