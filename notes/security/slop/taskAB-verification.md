# TASK A + B verification (for lane2) - do not commit (security hold; user triages)

Each claim checked against our source AND, where reachable, the image bytes. "verified (image)"
= I confirmed it in the image this pass; "verified (source) + image-via-repro" = I confirmed the
source and the image match rests on an existing byte-exact/instruction-complete/identical-module
reproduction (cited), not a fresh disasm by me; "observed" = source/strings only.

================================================================================================
## TASK A - MRTD coverage / TDVF metadata / G54

### A1. MRTD covers only the BFV - **VERIFIED (image)**
Source: `OvmfPkg/ResetVector/X64/IntelTdxMetadata.asm:66-112`. Only `_Bfv` has
`TDX_METADATA_ATTRIBUTES_EXTENDMR` (`:72`); `_Cfv` (`:80`), `_TdxHeapStack` (`:88`),
`_TdxInitMem` (`:96`), `_TdHob` (`:104`), `_OvmfPageTable` (`:112`) all carry attribute `0`.

Image: parsed the TDVF metadata descriptor directly from `images/gce-ovmf-tdx-624ac419.fd` at file
offset `0x1ff790` (signature 'TDVF', version 1, 6 sections):
```
sec0 BFV       attr=0x00000001  membase=0xffe20000 memsz=0x1e0000   <- EXTENDMR (in MRTD)
sec1 CFV       attr=0x00000000  membase=0xffe00000 memsz=0x20000    (Secure Boot default vars, NOT measured)
sec2 TEMP_MEM  attr=0x00000000  membase=0x811000   memsz=0xf000
sec3 TEMP_MEM  attr=0x00000000  membase=0x80b000   memsz=0x2000
sec4 TD_HOB    attr=0x00000000  membase=0x809000   memsz=0x2000     (NOT measured)
sec5 TEMP_MEM  attr=0x00000000  membase=0x800000   memsz=0x6000
```
Image matches source exactly. The SECURITY.md entry "TD launch measurement covers only the firmware
code volume" and the B13-moot note are **correct and image-confirmed**. Nothing overstated.

### A2. G54 - TD HOB not measured; SEC accepts host-flagged ranges (bit 28) up to 2 TiB
- TD HOB attribute 0 (not in MRTD): image sec4 above (attr 0). **VERIFIED (image)**.
- SEC logic - **VERIFIED (source)**; image via SecMain reproduction (see note):
  - `OvmfPkg/IntelTdx/TdxHelperLib/SecTdxHelper.c:390` `#define GCE_RESOURCE_ATTRIBUTE_SEC_ACCEPT
    BIT28` (= 0x10000000).
  - `:420` `AcceptMemoryEndAddress = BASE_2TB;`
  - `:432` accepts only `ResourceType == BZ3937_EFI_RESOURCE_MEMORY_UNACCEPTED &&
    (ResourceAttribute & GCE_RESOURCE_ATTRIBUTE_SEC_ACCEPT) != 0`; clamped to 2 TiB at `:442-456`.
  - `ValidateHobList` allows the bit: the attribute-mask at `:624-650` includes
    `GCE_RESOURCE_ATTRIBUTE_SEC_ACCEPT`; and the valid-ResourceType table literally lists the bit-28
    value as an entry (`EFI_RESOURCE_TYPE_LIST[]`, `:560-569`, last element
    `GCE_RESOURCE_ATTRIBUTE_SEC_ACCEPT`) - the "apparently by mistake adds 0x10000000 to the valid
    ResourceType table" in G54, reproduced literally. **Confirmed, G54 wording accurate.**
  - Image note: SecMain is "functional / instruction-complete" (module-status.txt:34; remaining diff
    is library order only, lane5), i.e. the SEC logic is reproduced from the image instruction for
    instruction. So the bit-28/2 TiB logic is the image's. If you want a stricter "image bytes"
    stamp I can build SecMain and byte-diff the specific function, but it is gated on the lib-order
    item, not on the logic.

TASK A verdict: both measurement-map entries and the G54 sentence are correct; MRTD/CFV/TD HOB are
image-confirmed; the SEC accept logic is source-verified and image-instruction-complete.

================================================================================================
## TASK B - "Missing upstream security fixes"

### PRESENT

**U1 `07c49d5d40` (MSR-path TDVMCALL mask) + U42 `a1a6da80aa` (CPUID-path mask): no TDVMCALL path
exposes RBP - VERIFIED (image bytes).**
I searched the TDX image for the mask immediates. `mov ecx, 0xffcc` (b9 cc ff 00 00) is present at
image offsets `0x1cf2e5` and `0x1d1528` (the two TDVMCALL preambles; ledger: SecMain +
BootScriptExecutorDxe). The vulnerable `mov ecx, 0xffec` (b9 ec ff 00 00) has **zero** hits. Source:
`OvmfPkg/Library/CcExitLib/X64/TdVmcallCpuid.nasm:12` `TDVMCALL_EXPOSE_REGS_MASK 0xffcc`. So the
combined "no TDVMCALL path exposes RBP" claim is directly image-verified (0xffcc on every path, no
0xffec anywhere). (This is the item an earlier ledger got wrong as "absent" from our own build; the
image is unambiguous.)

**U41 `c212fec9cf` (SNP non-VMPL0/no-SVSM pre-validation terminator): VERIFIED (source) + image via
reproduction.** `OvmfPkg/Library/BaseMemEncryptSevLib/X64/SecSnpSystemRamValidate.c`:
`SevSnpIsVmpl0` uses `UINT32 Status = AsmRmpAdjust(...); if (Status != 0) return FALSE;` (the fix -
compares the UINT32 result, not `EFI_ERROR()`), so the gate at `:83`
`if (!SevSnpIsVmpl0() && !AmdSvsmIsSvsmPresent()) SnpPageStateFailureTerminate();` is live. Ledger
status "verified (image + compare)" (SecMain instruction-complete; the code is in the BFV = MRTD).
SEV-SNP only, inert on TDX.

**U17 `1b53515d53`/`fac297724e` PixieFail CVE-2023-45234/45235: VERIFIED (source); image = observed.**
`NetworkPkg/UefiPxeBcDxe/PxeBcDhcp6.c` `PxeBcCacheDnsServerAddresses` (`:1356`) has the post-fix
length validation: rejects `DnsServerLen == 0` and `DnsServerLen % sizeof(EFI_IPv6_ADDRESS) != 0`
(`EFI_DEVICE_ERROR`), then a fixed single-address allocation/copy. That is the CVE-2023-45234 fix
shape. Caveat: UefiPxeBcDxe is not tracked byte-exact in module-status, so I rate the **image**
status "observed" (source + the delta-log note, not a disasm compare by me). If you need it firm I
can extract and compare the module.

### ABSENT

**CVE-2023-45236 (`1904a64bcc`, TcpDxe predictable ISN): VERIFIED ABSENT (source); image = observed
via identical-module repro.** `NetworkPkg/TcpDxe/TcpMisc.c:514-520` `TcpGetIss` is the pre-fix
predictable counter: `mTcpGlobalIss += TCP_ISS_INCREMENT_1; return mTcpGlobalIss;` (the fix replaced
this with a hashed/random ISN). So the predictable-ISN weakness is present (fix absent). Ledger
grounds the image side on TcpDxe reproducing identical without the fix; I confirmed the source is
pre-fix but did not re-run the byte compare this pass.

**CVE-2023-45237 (`4c4ceb2ceb`, weak network PRNG): VERIFIED ABSENT (source).**
`NetworkPkg/Library/DxeNetLib/DxeNetLib.c:896-915` `NetRandomInitSeed` is the pre-fix weak version:
it seeds from `gRT->GetTime` (hour/day/minute/second/nanosecond/year, XOR-combined) plus
`gBS->GetNextMonotonicCount` - a predictable, low-entropy, time-based seed (the doc comment even
says "Initialize a random seed using current time and monotonic count"). There is no RngLib /
`GetRandomNumberNN` / EFI_RNG_PROTOCOL call. The fix `4c4ceb2ceb` replaces this seed with a secure
RNG; that replacement is absent, so the weak PRNG is present. This closes the last observed-only
item in TASK B.

**U52 `fecf55a66a` (SEV-ES/SNP #VC drop APIC-page MMIO special-case): VERIFIED ABSENT (source) +
image via SecMain disasm (ledger).** `OvmfPkg/Library/CcExitLib/CcExitVcHandler.c` `ValidateMmioMemory`
(`:113`) still has the special-case the fix removes: `:126` comment "Allow APIC accesses...",
`:127` `Address = MemoryAddress & ~(SIZE_4KB - 1);`, `:128` `if (Address == GetLocalApicBaseAddress())
return 0;` (returns valid, allowing the host to emulate the APIC page). Ledger U52-v: image exact
without U52, 0.621 similarity with it. SEV-ES/SNP #VC path only; inert on a TD (no #VC on TDX).

### TASK B verdict / overstatement check
No claim is wrong or overstated. Sharpenings for the ledger/SECURITY.md:
- The "no TDVMCALL path exposes RBP" claim is now directly image-verified (0xffcc x2, no 0xffec) -
  can upgrade U1+U42's basis note to "image immediate scan" if useful.
- The network items (PixieFail present; ISN/PRNG absent) are source-solid but their **image** footing
  is "identical-module reproduction / observed", weaker than the SEC/TDVMCALL items which are in the
  MRTD'd BFV and instruction-complete. Worth keeping the "network stack little used at boot"
  qualifier that SECURITY.md already carries. I can firm the network image side with module extracts
  if you want them moved from observed to verified.

================================================================================================
## Firmed-up status of my earlier [inferred] items
- CPUID/MSR #VE host-controllability: still **[inferred]** at architecture level; NOT asserted as a
  SECURITY.md claim. (The one concrete, image-verified CPUID-path fact is U42: the CPUID TDVMCALL
  mask is 0xffcc, so RBP is not exposed.)
- `etc/e820` unmeasured on TDX: unchanged - it is the non-confidential memory path (a TD's map is
  the TD HOB), so not claimed as a TDX input; the TD memory-map point lives in G54.
