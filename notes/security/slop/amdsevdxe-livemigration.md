# lane5 (U38): AmdSevDxe SEV live-migration backport — decode + plan

Task (lane1): backport the KVMKVMKVM/SevLiveMigrationEnabled live-migration support missing from
AmdSevDxe (gap audit: notes/slop/gap-audit.md, out/gapaudit/AmdSevDxe.txt). SEV-only, LOWEST trust
priority (the TDX image never executes it at runtime; code must still be present for byte-identity).

## Provenance (confirmed)
Ashish Kalra's 2021 OVMF "Add AMD SEV Live Migration support" series (edk2-devel, patchew
cover.1629380011 / cover.1649178155). NEVER merged to edk2 master — so it is NOT in our git history
(grep for KvmDetect*/SevLiveMigrationEnabled/MemEncryptHypercallLib = 0 hits). It is a reconstruction
from the patch series + the target binary, not a cherry-pick. v6 split patch 1 into three; v8 moved
the detect fn into a new header and "failed to apply to master" (so GCE carried it on their fork).

## Scope split (from out/gapaudit/AmdSevDxe.txt: target +651 insns vs our build)
lane1 scoped MY piece to the live-migration part (~84+34 insns). The other AmdSevDxe gaps are NOT
mine / not live-migration:
 - t:0x756 (205) 'BasePvalidate'/'Invalidate'/'Validate' + t:0xaa7 (60): SEV-SNP page-state-change /
   Pvalidate in DxeMemEncryptSevLib. Separate concern.
 - PvUefiLib net +34 (PvUefiStreamOut/PvUefiCall shape): lane2's G21 PvUefiLib work.
 - String.c / LShiftU64 / SnpPageStateChange helpers: pulled in by the above.

## Live-migration feature, fully decoded from target (out/gapaudit/tgt/AmdSevDxe.efi, VMA base 0):
FD/module addresses below are module-relative in the extracted target.

1. KvmDetectSevLiveMigrationFeature  @0x1315 (84 insns), __func__ string present. BOOLEAN, no args.
   for (mKvmLeaf = 0x40000000; mKvmLeaf <= 0x4000FFFF; mKvmLeaf += 0x100) {
     AsmCpuid(mKvmLeaf, NULL, (UINT32*)&Sig[0], (UINT32*)&Sig[4], (UINT32*)&Sig[8]);  // Sig[12]='\0'
     if (AsciiStrCmp(Sig, "KVMKVMKVM") == 0) {
       DEBUG((DEBUG_INFO, "%a: KVM Detected, signature = %a\n", __func__, Sig));
       AsmCpuid(mKvmLeaf+1, &RegEax, &RegEbx, &RegEcx, &RegEdx);   // leaf 0x40000001
       if (RegEax & (1 << KVM_FEATURE_MIGRATION_CONTROL)) {        // bit 17
         DEBUG((DEBUG_INFO, "%a: SEV Live Migration feature supported\n", __func__));
         return TRUE;
       }
     }   // else / not-set: continue scanning leaves
   }
   return FALSE;
   NOTE target checks bit 17 (testb $0x2 at Eax byte 2 => bit 17). KVM_FEATURE_MIGRATION_CONTROL=17.

2. Cached wrapper (MemEncryptSevLiveMigrationIsEnabled)  @0x1255 (11 insns), two file-static BOOLEANs
   (mSevLiveMigrationStatusChecked @.data 0x7a10, mSevLiveMigrationStatus @0x7a11):
   if (!Checked) { if (KvmDetectSevLiveMigrationFeature()) Status = TRUE; Checked = TRUE; }
   return Status;

3. AmdSevDxeOnEndOfDxe  @0x5da5 (34 insns), __func__ = "AmdSevDxeOnEndOfDxe". EndOfDxe event cb:
   Data = MemEncryptSevLiveMigrationIsEnabled();   // BOOLEAN on stack
   if (Data) {
     Status = gRT->SetVariable(                      // *0x58(gRT) = SetVariable
       L"SevLiveMigrationEnabled",
       &gAmdSevMemEncryptGuid,                        // value 0cf29b71-9e51-433a-a3b7-81f3ab16b875
       EFI_VARIABLE_NON_VOLATILE|EFI_VARIABLE_BOOTSERVICE_ACCESS|EFI_VARIABLE_RUNTIME_ACCESS, // 7
       sizeof(Data),                                  // 1
       &Data);
     DEBUG((DEBUG_INFO, "%a: Setting SevLiveMigrationEnabled variable, status = %lx\n",__func__,Status));
   }

4. AmdSevDxeEntryPoint += (the +22 insns, near its tail, after the SNP block): register the callback
   gBS->CreateEventEx(EVT_NOTIFY_SIGNAL, TPL_CALLBACK, AmdSevDxeOnEndOfDxe, NULL,
                      &gEfiEndOfDxeEventGroupGuid, &Event);
   on error: DEBUG((DEBUG_ERROR, "%a: CreateEventEx(): %r\n", __func__, Status));  // __func__=AmdSevDxeEntryPoint

## OPEN QUESTION for lane1 (placement = scope):
The upstream series puts KvmDetect + the cached IsEnabled in the mem-encrypt LIBRARY
(DxeMemEncryptSevLib), shared across modules; only the variable-set + EndOfDxe reg live in AmdSevDxe.
If GCE kept that split, this is a SHARED DxeMemEncryptSevLib change (charter: clear with integrator;
affects every DxeMemEncryptSevLib consumer's layout in BOTH images). If GCE made it AmdSevDxe-local,
it's contained. Need to determine whether any OTHER image module references
MemEncryptSevLiveMigrationIsEnabled (upstream SetMemoryEncDec calls it for the hypercall path).
Also needs a new GUID gAmdSevMemEncryptGuid (0cf29b71-...) in a shared .dec (OvmfPkg.dec) + AmdSevDxe
.inf [Guids]/[LibraryClasses] (UefiRuntimeServicesTableLib for gRT, gEfiEndOfDxeEventGroupGuid).

STATUS: COMMITTED as G70 = 780f747066 (on lane5-repro, atop 6093c12bb1).
lane1 decisions applied: ledger G70 (not U); GUID in OvmfPkg.dec via Include/Guid/MemEncryptLib.h;
rating review; mirror the library placement (target function boundaries put KvmDetect@0x1315 and the
cached wrapper@0x1255 among DxeMemEncryptSevLib functions, so detect+IsEnabled went in
DxeMemEncryptSevLibInternal.c, appended at end -> no existing __LINE__ shift; variable-set +
EndOfDxe registration in AmdSevDxe). SEV-gated (entry point returns early on !MemEncryptSevIsEnabled,
so inert on TDX) -- confirmed.

Files: OvmfPkg.dec (+gAmdSevMemEncryptGuid {0cf29b71-...}), OvmfPkg/Include/Guid/MemEncryptLib.h (new),
OvmfPkg/Include/Library/MemEncryptSevLib.h (+prototype), DxeMemEncryptSevLibInternal.c (+2 fns),
AmdSevDxe.c (+AmdSevDxeOnEndOfDxe, +CreateEventEx, +includes, +Event local), AmdSevDxe.inf (+2 Guids,
+UefiRuntimeServicesTableLib).

RESULT (within-worktree before/after, isolated by revert+rebuild):
  BEFORE: AmdSevDxe target 6544 / built 5862 insns, delta +682; KVMKVMKVM(84) + SevLiveMigration(34)
          present as target-only gaps.
  AFTER:  target 6544 / built 6100, delta +444 (238 insns closed). MemEncryptSevLiveMigrationIsEnabled
          now anchors target 0x1315-0x142a (the KvmDetect/KVMKVMKVM region) at net +1; the
          SevLiveMigration variable gap (t:0x5da5) is closed. Module size 112000 -> 113344
          (target 123392 -- still DIFF; remaining gaps are the SNP Pvalidate 0x756 + PvUefiLib shape,
          not live-migration).
  NO-LOSS: compare 82 IDENTICAL / 29 DIFF / 6 REBASED, zero regression vs work/compare-main.txt (the
          new lib fns are stripped where unreferenced, so other DxeMemEncryptSevLib consumers unchanged).
