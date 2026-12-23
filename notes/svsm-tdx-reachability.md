# SEV-SNP / SVSM code reachability on a TDX boot (GCE OVMF)

Question (from the user, routed via lane1): the GCE TDX image carries upstream's
AMD SEV-SNP/SVSM code. On a TDX boot, which of it is actually reached, from
where, under what guard, and is any guard decided by host-controlled values?

Scope of evidence: HLIL read for SecMain, AmdSevDxe, TpmMmioSevDecryptPei,
PlatformPei, TdxDxe (research/goog-edk2/modules/tdx/*.txt). No HLIL was available
for CpuMpPei, CpuDxe, BootScriptExecutorDxe, IoMmuDxe, FvbServicesRuntimeDxe,
CcExitLib or MpInitLib — their verdicts below are INFERRED from the shared guard
architecture and are marked [INFER]; they need their own HLIL/disasm for
address-level evidence.

## 1. The discriminator architecture under TDX

Two independent "am I confidential, and which kind" signals exist:

- **TdIsEnabled()** — intrinsic to executing as a TD (the TD is entered through
  the TDX-module reset path). NOT host-spoofable at runtime. This is the sound
  gate for TDX-vs-SEV.
- **MemEncryptSevIsEnabled() / MemEncryptSevEsIsEnabled() /
  MemEncryptSevSnpIsEnabled()** — the SEV family. Every copy seen computes SEV
  status the same way: `CPUID(0x80000000)`; if max-leaf >= `0x8000001F` then
  `CPUID(0x8000001F)` and test EAX bit 1 (SEV) / bit 3 (SNP); only then
  `RDMSR(0xC0010131)` (SEV_STATUS) for the live bits. Evidence:
  - AmdSevDxe: 0x40063c / 0x400643 (`CPUID 0x8000001F`), 0x400650
    (`RDMSR 0xC0010131`); again at 0x401194/0x4011b1/0x4011c0; 0x4012b3.
  - TpmMmioSevDecryptPei: 0x8b512c/0x8b5133 (`CPUID 0x8000001F`),
    0x8b6419/0x8b6436 (same).
  - SecMain: 0xfffd0aa0 (`CPUID 1` -> `CPUID 0x80000000` -> `CPUID 0x8000001F` ->
    `RDMSR 0xC0010131`); the SevSnp predicate `return RDMSR(0xC0010131) >> 2 & 1`
    at 0xfffdb917.

So **SEV reachability under TDX hinges entirely on what `CPUID(0x8000001F)`
returns inside the TD.**

### Where CPUID(0x8000001F) comes from inside the TD — the key result

SecMain's #VE handler services guest `CPUID` from a **TD CPUID configuration
table**, not from a live host call:
- The handler walks a table at `base+0x80e010`, stride 0x30, matching the leaf
  (`*(rcx+0x80e010) == leaf`) and sub-leaf (`+0x80e014`); it then returns
  EAX/EBX/ECX/EDX from `+0x80e028/+0x80e02c/+0x80e030/+0x80e034`
  (0xfffccf13..0xfffccf51).
- Leaf `0x8000001F` is special-cased: `if (sub_fffcc398()) EAX |= 0x10000000`
  (bit 28) — 0xfffccf67..0xfffcd10c. `sub_fffcc398` just returns the byte flag
  `*0x80d148 != 0` (a firmware feature flag, set on the TD path), so the only
  firmware-forced bit is 28, which is NOT the SEV (1) or SNP (3) bit.
- That table is the TD's CPUID virtualisation config: fixed at TD build and part
  of the TD's measured launch state (TDCS/TDINFO), not a runtime channel the host
  answers per-instruction.

RDMSR/WRMSR #VE, by contrast, ARE forwarded live to the host:
SecMain's #VE handler issues `TdVmCall(0x1F=RDMSR)` / `TdVmCall(0x20=WRMSR)`
(`sub_fffd1500(0x1f,..)` at 0xfffce862, `0x20` at 0xfffce7f4). So **any MSR that
#VEs — including SEV_STATUS 0xC0010131 — returns a host-supplied value.** But the
SEV code only reads SEV_STATUS *after* `CPUID(0x8000001F)` EAX bit 1 is set, so
the measured CPUID config gates the host-controlled MSR.

Net: for a correctly-built Intel TD, `CPUID(0x8000001F)` reports no AMD SEV
(bits 1/3 clear), so every `MemEncryptSev*IsEnabled()` returns FALSE and the
SEV_STATUS MSR is never consulted. **All SEV/SNP/SVSM code is reachable-but-inert
(guard FALSE), not active.**

## 2. Per-module verdict

| Module | SEV/SVSM code present | Call path to it | Guard | Verdict on TDX |
|---|---|---|---|---|
| SecMain | SEV-ES GHCB MSR protocol (WRMSR/RDMSR 0xC0010130: 0xfffcc765, 0xfffcc801, 0xfffcf94f, 0xfffdb8cd–0xfffdb9f4); SevSnp predicate 0xfffdb917 | SEC reset -> CcExitLib #VC / VmgExit helpers | #VC is never raised on a TD (TDX delivers #VE/0x14, not #VC/0x1D); SEV helpers behind SevEs/Snp predicates | reachable but INERT; the TD runs the #VE path (0xfffce47d, #VE handler) instead. The GHCB-MSR code is SEV-only and the #VC vector is not delivered to a TD. |
| CcExitLib (#VC handler, SVSM calling-area MSR) | CONFIRMED PRESENT: `AsmVmgExit` leaf (`vmgexit; ret`) + GHCB MSR 0xC0010130 + SVSM CAA handling; the real CpuMpPei/CpuDxe copies carry 9 VMGEXIT sites each (GHCB + SVSM protocol) | SEV-ES #VC handler / GHCB + SVSM calling protocol, behind SevEsIsEnabled/SevSnpIsEnabled; #VC/0x1D IDT vector | #VC/0x1D not delivered to a TD; SEV gates FALSE | **CONFIRMED** present, registered, never invoked -> INERT (disasm, item 2) |
| AmdSevDxe | SEV detect (0x40063c..0x400650, 0x401194..); SNP page-state/validate path | AmdSevDxeEntryPoint (DEBUG "AmdSevDxeEntryPoint" 0x405d56) | entry gated by SevIsEnabled/CcProbe; SNP work gated by SevSnpIsEnabled | reachable but INERT (SevIsEnabled FALSE); on a TD its real job is the TDX memory-accept/attr path, not SEV. |
| TpmMmioSevDecryptPei | SEV page decrypt (SetMemoryEncDec 0x8b930d; SEV detect 0x8b512c, 0x8b6419) | PEIM entry (own entry fns byte-exact) | SetMemoryEncDec / page-state gated by SevIsEnabled | reachable but INERT; module entry runs, SEV decrypt is a no-op under TDX. SEV-only module per the TDX-focus decision. |
| MemEncryptSevLib (SetMemoryEncDec, InternalSetPageState, PVALIDATE, SnpPageStateFailureTerminate) | yes (seen in TpmMmioSevDecryptPei's link set) | callers in AmdSevDxe/IoMmuDxe/FvbServicesRuntimeDxe/TpmMmio | each entry starts with SevIsEnabled/SevSnpIsEnabled early-return | reachable but INERT (early-return when not SEV) |
| IoMmuDxe | CONFIRMED: MemEncryptSevLib SEV detect (CPUID 0x8000001F @0x713, RDMSR SEV_STATUS @0x720), SEV-aware port I/O (0x730/0x7d0), SNP page-state + GHCB MSR 0xC0010130 (@0xbb4), work-area gate @0x826 | IoMmuDxe Map/Unmap -> MemEncryptSev*; on TDX uses MemEncryptTdx (G30) | SEV core @0x6f0 returns 0 on TD (CPUID 0x8000001F bit1 clear @0x719) | **CONFIRMED** SEV branch INERT; port-I/O takes non-SEV `rep ins/outs`; the TDX branch (MemEncryptTdx) is active (disasm, item 2) |
| FvbServicesRuntimeDxe | CONFIRMED: identical MemEncryptSevLib (CPUID 0x8000001F @0x1643, RDMSR SEV_STATUS @0x1650, GHCB MSR @0x1ae4) | FVB init / varstore share | SEV core returns 0 on TD | **CONFIRMED** INERT on TDX (disasm, item 2) |
| CpuMpPei / CpuDxe | CONFIRMED PRESENT: real OvmfPkg AmdSvsmLib (`AmdSvsmLib.c` string, "Vmsa"). `AmdSvsmSnpVmsaRmpAdjust` (CpuMpPei.0 @0x3a24) has BOTH arms: SVSM-present check (global @0x1385c + `[+0x148]`) -> SVSM calling protocol (VMGEXIT/CAA, `call 0x3abe`), else direct `RMPADJUST` leaf (`call 0x6250`, opcode @0x6259). 1 RMPADJUST + 9 VMGEXIT per module | MpInitLib AP creation (CreateSevEsVmsa / vCPU SVSM path) | reached only when SevSnpIsEnabled (AP VMSA creation); SVSM arm needs AmdSvsmIsSvsmPresent too | **CONFIRMED present, INERT on TD**: SevSnpIsEnabled FALSE -> MpInitLib never calls it; TD AP bring-up uses the TDX mailbox (disasm, item 2 rev 2) |
| BootScriptExecutorDxe | PRESENT: `AmdSvsmLib.c` not in this module; 1 CcExitLib `AsmVmgExit`, no RMPADJUST/PVALIDATE (it does no AP VMSA work) | S3 boot script | SEV detect FALSE on TD | **CONFIRMED** INERT (and GCE ships no NV varstore/S3) (disasm, item 2) |
| MpInitLib | links the real AmdSvsmLib (above). Calls `AmdSvsmSnpVmsaRmpAdjust` on the SEV-SNP AP-creation path | AP bring-up | SevSnpIsEnabled FALSE on TD | **CONFIRMED** present, INERT on TD; SVSM/RMPADJUST never reached (disasm, item 2 rev 2) |

## 3. Findings to flag

1. **No SEV/SNP/SVSM code is *active* on a correctly-built Intel TD.** Every path
   is gated by a `MemEncryptSev*IsEnabled()` that is FALSE, or by the #VC vector
   that a TD never receives. The SEV/SNP code — and the real OvmfPkg AmdSvsmLib
   (SVSM VMSA/RMPADJUST + CAA protocol, finding 6) — is present (upstream, shipped)
   but inert.

2. **The SEV gate rests on a host-SET-at-build, measured value, not a live host
   channel.** `CPUID(0x8000001F)` comes from the TD CPUID config table
   (0x80e010), which the host supplies at TD creation but which is part of the
   TD's measured launch state. A host that set the SEV/SNP bits there would (a)
   have to do so within what the Intel TDX module permits for AMD leaves, and (b)
   have it reflected in attestation. So it is not a silent runtime spoof — but it
   IS host-provided config, and a verifier should confirm `CPUID(0x8000001F)`
   bits 1/3 are clear in the measured TD config. [partly INFER on TDX-module
   policy for AMD leaves.]

3. **SEV_STATUS (0xC0010131) and all #VE'd MSRs are live-host-controlled**
   (TDVMCALL forward, 0xfffce862). They sit *behind* the CPUID gate, so they only
   matter if CPUID(0x8000001F) already says SEV. No path was seen that reads
   SEV_STATUS without the CPUID gate first; worth a targeted check in the
   MemEncryptSevLib copies I could not read.

4. **Pre-CC-type SEV code: CONFIRMED (was [INFER]).** Reset vector reviewed at
   address level — see [reset-vector-tdx-review.md](reset-vector-tdx-review.md).
   A TD enters in protected mode and branches away from the legacy/SEV real-mode
   entry at the first instruction (`0xfffffff0`, CR0.PE). The only operations
   before `GuestType=TDX` is set (`0xfffffa21`) are a GDT load and four
   measured-config CPUIDs in `IsTdx` (`0xfffff9a2`: leaves 0,1,0,0x21). No RDMSR,
   WRMSR, GHCB, TDCALL/VMCALL or fw_cfg access runs before the CC type is known.
   `CheckSevFeatures` (CPUID 0x8000001F / RDMSR SEV_STATUS, `0xfffffbb1`) and the
   GHCB-MSR #VC handler (`0xfffffc41`) sit on dispatch arms taken only when
   GuestType != TDX, and would exit at the CPUID gate anyway. **No pre-CC-type
   host-controlled input exists in the reset vector.**

5. **bit 28 of CPUID(0x8000001F)** is force-set by the firmware under a feature
   flag (`*0x80d148`); it is not a SEV/SNP capability bit, so it does not affect
   SEV detection — noted only so a reader of the config isn't surprised by it.

6. **The real OvmfPkg AmdSvsmLib (RMPADJUST/VMSA + SVSM calling protocol) IS
   compiled into this image — present but inert on a TD** (item 2 rev 2, disasm).
   `AmdSvsmLib.c` appears in SecMain, CpuMpPei, CpuDxe and AmdSevDxe (OvmfPkg's real
   lib, not UefiCpuPkg `AmdSvsmLibNull`/`AmdSvsmLibNull.c`). `AmdSvsmSnpVmsaRmpAdjust`
   (CpuMpPei.0 @0x3a24) selects on an SVSM-present global (`@0x1385c` + `[+0x148]`):
   if SVSM present -> SVSM calling protocol (VMGEXIT to the CAA, `call 0x3abe`); else
   the direct `RMPADJUST` leaf (`call 0x6250`, opcode `f3 0f 01 fe` @0x6259).
   CcExitLib's #VC handler carries the SVSM CAA MSR handling. It is all inert under
   TDX: the VMSA/RMPADJUST path is reached only via MpInitLib AP creation on the
   SEV-SNP path (SevSnpIsEnabled FALSE on a TD), and the SVSM arm additionally needs
   AmdSvsmIsSvsmPresent; TD AP bring-up is the TDX mailbox.

   **Correction history:** my first item-2 pass reported "no RMPADJUST/PVALIDATE/
   SVSM compiled in" — that was WRONG. The image has two copies each of CpuMpPei
   (GUIDs EDADEB9D / 280251C4) and CpuDxe (1A1E4886 / 6490F1C5); I had disassembled
   the smaller copies, which lack AmdSvsmLib. The larger copies (CpuMpPei.0 81856 B,
   CpuDxe.0 140416 B) carry it. [OPEN: why two copies, and which is dispatched on a
   TDX boot — follow-up; does not change the inert verdict since both are SEV-gated.]

## Caveats
- RESOLVED (item 2): CcExitLib, IoMmuDxe, FvbServicesRuntimeDxe, CpuMpPei, CpuDxe,
  BootScriptExecutorDxe, MpInitLib verdicts are now CONFIRMED from disassembly
  (see the per-module table and findings 4/6). The earlier [INFER] caveat is
  retired. NB finding 6's correction history: the SVSM code IS present (I initially
  misread it as absent by scanning the wrong module copy).
- The TDX-module's exact CPUID-virtualisation policy for AMD leaf 0x8000001F
  (does it force 0, or pass the TD-config value?) is asserted from how SecMain
  consumes the config table, not from the module itself.
