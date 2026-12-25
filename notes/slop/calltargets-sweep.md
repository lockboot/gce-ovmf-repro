# calltargets.py sweep: hidden call-target differences across the 18 DIFF modules

funcmatch masks call/jmp targets, so a function counted "exact" can call a DIFFERENT callee in
the image than in ours. tools/calltargets.py walks every exact-matched function, pairs its
instructions image-vs-ours, and for each inter-function call compares the callee BY MASKED BODY
(not name -- duplicate-body funcs make name pairing arbitrary). Confidence HIGH = caller body
unique AND our callee body unique in the module (filters duplicate-body caller mis-pairings, the
main false-positive source). Tag: `wrong-callee` = our callee is itself byte-EXACT (so the image
should call its twin; calling something else is a true hidden divergence); `callee-is-DIFF` = our
callee is a non-exact function, so an unpaired image target is just that function's known
divergence, not a hidden wrong-callee.

## HIGH wrong-callee (hidden, our-callee exact) -- the real targets

1. **StrSize -> StrLen (ours) vs StrnLenS (image)**  [UiApp, BdsDxe; applies to all StrSize callers]
   CONFIRMED real. Image StrSize (0x1899) is byte-identical to ours EXCEPT it calls StrnLenS
   (BaseLib SafeString) where ours calls StrLen (BaseLib String). i.e. Google's MdePkg BaseLib
   StrSize is the safe-string variant. One BaseLib source/Pcd difference; masked so StrSize counts
   "exact". Fix in BaseLib (StrSize impl), affects every StrSize consumer.

2. AllocateRuntimePool -> InternalAllocatePool (ours) vs InternalAllocatePages (image) [SecurityStubDxe]
   LIKELY FALSE POSITIVE: AllocateRuntimePool/AllocateRuntimePages have near-identical masked
   bodies; residual caller mis-pairing slipped the uniqueness filter. Verify before acting.

3. Pkcs7FreeSigners -> free (ours) vs SHA512_Init (image) [SecurityStubDxe]
   FALSE POSITIVE: `free` is tiny; the image callee was named SHA512_Init by a body-match
   coincidence. Not real.

## Notable systemic callee-is-DIFF (not hidden, but one root cause)

- **PvUefiGoneVirtual**: in AmdSevDxe, DxeCore, PlatformDxe, PlatformPei, PvUefiPei,
  SecurityStubDxe, Tcg2Pei, UiApp (low-conf in BdsDxe, Tcg2Dxe), our PvUefiGoneVirtual is
  `mov mPvUefiGoneVirtual(%rip); ret` (reads a runtime global) while the image's is a `xor
  eax,eax; ret` constant-FALSE stub. So PvUefiGoneVirtual is reconstructed as a global read where
  the image returns a constant. It is a non-exact function (visible at function level), but it is
  ONE PvUefiLib root cause reached from ~8 modules via PvUefiCall/RequestInPlace/Log*/SetMode/
  Get*/Authenticode/X509. -> PvUefiLib owners (lane3/lane4): is PVUEFI_GONE_VIRTUAL meant to be a
  compile-time constant?

- Other HIGH callee-is-DIFF are the module's own non-exact functions reached from an exact caller
  (expected divergence, not hidden): CoreLoadPeImage, EmulateFallbackShim, GetFileInfo,
  ApplyPcdWindowOverrides, InstallQemuFwCfgTables, Tcg2MeasurePeImage/GptTable,
  IsCertHashFoundInDbx, ShouldProcessHashExtendEvent, BuildNonHostInfo (parked), PvUefiPkcs7GetSigners,
  and _ModuleEntryPoint -> ProcessLibraryConstructorList / module Initialize.

## low (duplicate-body caller mis-pairing -- noise, do not chase)

alloc wrappers (AllocateZeroPool/CopyPool/RuntimePool vs InternalAllocatePool/Pages),
SPrint family (AsciiSPrint/UnicodeSPrintAsciiFormat vs *VSPrint), LShiftU64 vs RShiftU64,
MmioAnd/Or vs Io, SHA256/384/512 dispatch vs BCM_sha1_*, AsmRead/WriteGdtr/Idtr, IoWriteFifo8 vs
TdIoReadFifo8. All are byte-identical-bodied siblings differing only in the masked call target;
funcmatch pairs the wrong sibling.

Tool: tools/calltargets.py (lane copy). Full output: scratch ct2.txt. Total 168 sites across 18
modules; the actionable hidden one is StrSize.
