# fnlint sweep over all 29 DIFF modules (cleaned, with mis-pairing guards)

Re-run by lane5, 2026-12-24, on goog-repro tip cd0e246f67 (compare 85/29/5; metrics non-exact 240 of
10011). Tool: tools/fnlint.py with the three mis-pairing guards now in place. Supersedes the first
sweep. Written for the lane team (lane1-coord dispatches non-PvUefiLib leads).

## Guards and their effect

fnlint now tags and ranks-last (does not delete) findings that trip a mis-pairing guard:
1. **contradicted by an IDENTICAL/REBASED module** -- the built (object, symbol) is byte-exact there,
   so the source is right and the DIFF-module finding is fnbound pairing the wrong function.
2. **frame delta > 0x40** between target and built.
3. **call-count over a mis-bounded range** -- fnbound over-split the symbol and the target calls sum
   to the built count, or the target range exceeds built size by >0x50 (merged next function in).

Effect: **535 of 776 findings demoted (69%)**, 241 survive at the top. This retroactively kills, as
auto-demoted noise, three leads from the first sweep: **MmioExit** (SysV in BootScriptExecutorDxe,
IDENTICAL), **TdIsEnabled** (byte-exact in an IDENTICAL module), **AlterAcpiTable** (fnbound merged
the next function, real target is 27 calls = ours), plus SevNoRepIo / CcExitHandleVe / the BaseLib /
IoLib closure functions.

**Known residual-noise source the guards do NOT catch:** a function byte-exact *within a DIFF
module*. Shell (59 survivors), ConPlatformDxe, DriverHealthManagerDxe have 0 non-exact functions
(metrics), so every survivor there is a mis-pairing of a byte-exact function -- the module-level
IDENTICAL guard can't see per-function exactness. A future 4th guard could read out/<snap>/diff/
<mod>.fn (make fnmatch) and suppress findings on functions fnmatch marks exact. Until then: ignore
all survivors in a module whose metrics line shows N/N functions exact.

## PvUefiLib leads (lane5 -- mine), ranked; identical across consumers => PvUefiLib source

1. **PvUefiPortIOCall missing r12 save** -- conf 1.00 in EVERY consumer (AmdSevDxe, BdsDxe, DxeCore,
   PlatformDxe, PlatformPei, PvUefiPei, SecurityStubDxe, Tcg2Dxe, Tcg2Pei, UiApp, PvUefiRuntimeDxe).
   Target frame 0x28 saves [r15,r14,r12,rbx]; ours frame 0x20 saves [r15,r14,rbx]. The image uses one
   more callee-saved register (r12) -- our PvUefiPortIOCall body uses one fewer long-lived local.
   This is the clearest new lead the guards surfaced; one PvUefiLib.c fix hits all consumers.
2. **PvUefiCall 25/23 call sites** -- conf 1.00 every consumer, incl. PvUefiRuntimeDxe (so NOT the
   GONE_VIRTUAL DCE, which is fixed). +2 calls the image makes that we fold; shared with the runtime
   instance. Smaller residue.
3. **PvUefiGetVariable / PvUefiGetNextVariableName null-check form** -- conf 1.00 (PvUefiPei, Tcg2Dxe,
   Tcg2Pei). Target is a leaf (frame 0x28, saves=[]) with separate early returns (jne); ours saves all
   callee regs and ORs the null checks (jbe). Fix: separate `if (x == NULL) return` per pointer.
4. **PvUefiGetFirmwareInfo** -- conf 0.90-1.00 (Tcg2Dxe, Tcg2Pei): frame/saves + branch form.
5. **PvUefiRuntimeDxeInitialize / PvUefiGetNextVariableName (RuntimeDxe)** -- my last-phase residues
   (extra r15/r14 saves; extra r13 save). Handle with the .bss/layout pass.
6. **PvUefiGoneVirtual body** -- G21 residue: global read vs image constant 0; separate-object/weak
   follow-up (see [[gonevirtual-dce-lever]]).

## Other-lane leads (re-run `python3 tools/fnlint.py <mod>` -- it now self-ranks; take the top,
## non-tagged findings only, and skip modules that are N/N exact)

Surviving, likely-genuine, by area:
- **lane4 (CPU/Platform/Tdx/FwCfg)**: PCD cell-vs-inline const forms remain the solid class --
  ShadowMicrocodePatchByPcd and PlatformGetFirstNonAddressCB (target reads a .rodata cell our build
  inlines, or vice versa) => DSC FixedAtBuild override candidates. QemuFwCfg small call-count deltas.
- **lane3 (Tcg2/SEV)**: Tcg2 Tpm2PcrReadForActiveBank / ShouldProcessHashExtendEvent return-value
  form; most SEV-cluster convention findings were demoted as IDENTICAL-contradicted.
- **unowned**: HiiConstructConfigHdr convention (PlatformDxe, UiApp); DxeCore CoreInsertEventTimer PCD
  cells; BdsDxe/UiApp boot-manager return-value forms (lower confidence).

Per-module survivor counts (headers): Shell 59 (ALL noise, 0 non-exact), BdsDxe 21, DxeCore 18,
UiApp 16, PlatformPei 15, CpuMpPei@EDADEB9D 14, CpuDxe@1A1E4886 14, SecurityStubDxe 9, Tcg2Pei 8,
Tcg2Dxe 8, QemuFwCfg 5, PvUefiRuntimeDxe 5, PvUefiPei 5, CpuMpPei@280251C4 5, SecMain 4, PlatformDxe
4, PeiCore 4, IoMmuDxe 4, AmdSevDxe 4, TdTcg2Dxe 3, LegacyBiosDxe 3, FvbServicesRuntimeDxe 3,
ConPlatformDxe 3 (noise), TdxDxe 2, Tcg2PlatformPei 2, Tcg2ConfigPei 2, TpmMmioSevDecryptPei 1.
- ShadowMicrocodePatchByPcd, PlatformGetFirstNonAddressCB: contradicted by IDENTICAL modules (lane4).
- MtrrLibGetCompatibleTypes: byte-exact per gapaudit in CpuDxe and PlatformPei; flagged on a frameless fragment (lane4).
- TdxDxe AlterAcpiTable: target has 27 calls like ours; fragment artefact (lane4).
