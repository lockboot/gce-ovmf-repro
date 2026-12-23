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
| CcExitLib (#VC handler, SVSM calling-area MSR) | [INFER] #VC handler + SVSM GHCB/call-area | IDT vector 0x1D | #VC/0x1D not delivered to a TD | [INFER] registered, never invoked -> INERT |
| AmdSevDxe | SEV detect (0x40063c..0x400650, 0x401194..); SNP page-state/validate path | AmdSevDxeEntryPoint (DEBUG "AmdSevDxeEntryPoint" 0x405d56) | entry gated by SevIsEnabled/CcProbe; SNP work gated by SevSnpIsEnabled | reachable but INERT (SevIsEnabled FALSE); on a TD its real job is the TDX memory-accept/attr path, not SEV. |
| TpmMmioSevDecryptPei | SEV page decrypt (SetMemoryEncDec 0x8b930d; SEV detect 0x8b512c, 0x8b6419) | PEIM entry (own entry fns byte-exact) | SetMemoryEncDec / page-state gated by SevIsEnabled | reachable but INERT; module entry runs, SEV decrypt is a no-op under TDX. SEV-only module per the TDX-focus decision. |
| MemEncryptSevLib (SetMemoryEncDec, InternalSetPageState, PVALIDATE, SnpPageStateFailureTerminate) | yes (seen in TpmMmioSevDecryptPei's link set) | callers in AmdSevDxe/IoMmuDxe/FvbServicesRuntimeDxe/TpmMmio | each entry starts with SevIsEnabled/SevSnpIsEnabled early-return | reachable but INERT (early-return when not SEV) |
| IoMmuDxe | [INFER] SNP page-state when sharing DMA bounce buffers | IoMmuDxe entry / Map/Unmap | SevIsEnabled; on TDX uses MemEncryptTdx (your G30) instead | [INFER] SEV branch INERT; the TDX branch (MemEncryptTdx) is the active one |
| FvbServicesRuntimeDxe | [INFER] SNP page-state when making the varstore shared | FVB init | SevIsEnabled | [INFER] INERT on TDX |
| CpuMpPei / CpuDxe | [INFER] AmdSvsmLib (RMPADJUST/VMSA via SVSM for AP bring-up) | MpInitLib AP creation | SevSnpIsEnabled && SVSM-present | [INFER] INERT; TD AP bring-up uses the TDX mailbox, not RMPADJUST/SVSM |
| BootScriptExecutorDxe | [INFER] AmdSvsmLib (S3 resume) | S3 boot script | SevSnpIsEnabled && SVSM-present | [INFER] INERT on TDX (and GCE ships no NV varstore/S3) |
| MpInitLib | [INFER] RMPADJUST via SVSM | AP bring-up | SevSnpIsEnabled | [INFER] INERT |

## 3. Findings to flag

1. **No SEV/SNP/SVSM code is *active* on a correctly-built Intel TD.** Every path
   is gated by a `MemEncryptSev*IsEnabled()` that is FALSE, or by the #VC vector
   that a TD never receives. The code is present (upstream, shipped) but inert.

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

4. **Pre-CC-type SEV code:** a TD is entered through the TDX-module reset path, so
   the firmware executes as a TD from its first instruction and the #VE handler
   (not #VC) is what runs; the OVMF legacy reset-vector SEV-ES detection is on the
   non-TD entry. I did not have the ResetVector/SEC-earliest HLIL to confirm no
   SEV MSR/CPUID executes before the TD/SEV branch; flagging as the one spot that
   deserves direct reset-vector review. [INFER]

5. **bit 28 of CPUID(0x8000001F)** is force-set by the firmware under a feature
   flag (`*0x80d148`); it is not a SEV/SNP capability bit, so it does not affect
   SEV detection — noted only so a reader of the config isn't surprised by it.

## Caveats
- Verdicts for CcExitLib, IoMmuDxe, FvbServicesRuntimeDxe, CpuMpPei, CpuDxe,
  BootScriptExecutorDxe, MpInitLib are [INFER] from the universal guard pattern;
  they need those modules' HLIL for address-level call-path evidence.
- The TDX-module's exact CPUID-virtualisation policy for AMD leaf 0x8000001F
  (does it force 0, or pass the TD-config value?) is asserted from how SecMain
  consumes the config table, not from the module itself.
