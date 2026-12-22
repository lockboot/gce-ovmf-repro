# PvUefiLib reconstruction notes (G21/G22/G23)

Working notes for reconstructing GCE's `PvUefiLib` + `PvUefiPei` + `PvUefiRuntimeDxe` from source.
Starting outline: `PVUEFI.md` (what it is, who links it, the function table). This file is the
per-function decode as it's pinned down. Source: `modules/tdx/PvUefiPei.{efi,txt}` (BN HLIL), ASSERT
file:line, strings. Companion method/playbook: `tools/reconstruct-module.md` (byte-matching levers).
Branch: `pvuefi-repro` off goog-repro `a0bc8d210b`. Integrator: the OVMF-build session.

## Transport (CONFIRMED from PvUefiPei HLIL)

Register block: I/O ports **0xAD80 + 4*Reg**, 32-bit. Under TDX these IoRead32/IoWrite32 go through the
TDX IoLib path so the host sees every access.
- `PvUefiRead(Reg)`  = sub_89c32d = `IoRead32 ((Reg << 2) + 0xAD80)`.
  Body: `DEBUG((DEBUG_VARIABLE, "PvUefi: %a Ln%d\n", __func__, __LINE__)); return IoRead32((Reg<<2)+0xAD80);`
- `PvUefiWrite(Reg, Data)` = sub_89c2d9 = `IoWrite32 ((Reg << 2) + 0xAD80, Data)`.
  Body: `DEBUG((DEBUG_VARIABLE, "PvUefi: %a Ln%d - data=0x%Lx\n", __func__, __LINE__, Data)); IoWrite32(...);`
  Arg order in the HLIL: sub_89c2d9(Data @ rsi [arg1], Reg @ rdi [arg2]) -> source is PvUefiWrite(Reg, Data).

KEY for line-layout reconstruction: nearly every PvUefiLib function opens with the trace macro
  DEBUG ((DEBUG_VARIABLE /*0x100*/, "PvUefi: %a Ln%d...\n", __func__, __LINE__, ...))
so each emits __func__ (exact fn name) + __LINE__. Together with the ASSERT line map this pins the source
line of many functions -> reconstruct PvUefiLib.c's line layout BEFORE writing bodies, so __LINE__ and the
ASSERT line numbers match. DEBUG levels seen: 0x100 DEBUG_VARIABLE (trace), 0x80000000 DEBUG_ERROR (ASSERT).
Collect every "PvUefi: %a Ln%d" call's (func, line) across PvUefiPei/RuntimeDxe/SecurityStubDxe to build
the full line table. NOTE: BN HLIL (.txt) does NOT surface the __LINE__ immediate (folded into unshown
varargs) -- read it from the disasm work/pvuefi/<MOD>.llvm.s: find each call to the DebugPrint thunk and
read the `mov $<line>, %rNN` (3rd/4th int arg = __LINE__) loaded just before it. Trace-site counts:
PvUefiPei 9, PvUefiRuntimeDxe 14, SecurityStubDxe 14 (overlapping, since PvUefiLib.c is shared -> ~20
distinct fns). Combined with the 13 ASSERT lines this reconstructs PvUefiLib.c's line layout.

`PvUefiCall()` = sub_89c881:
- `mRequest` (the PVUEFI_REQUEST_V1 buffer) = global `data_89f1a0`; copy size **0x145b0 bytes (83376)**
  = sizeof(PVUEFI_REQUEST_V1). Bounded by FixedPcdGet64(PcdOvmfPvUefiSharedMemSize)=0x20000 (assert 504).
- Predicate `sub_89cf0c()` selects the path:
  - ==0 FIXED path: request-PA global `data_89e190` defaults to **FixedPcdGet64(PcdOvmfPvUefiSharedMemBase)
    = 0x1600000** (NOT a literal -- a FixedAtBuild PCD, see below; assert PvUefiLib.c:503);
    `CopyMem(0x1600000, &mRequest, 0x145b0)`; `PvUefiWrite(0, 0x1600000)`; poll `PvUefiRead(0) & 3`
    while ==2 (busy); `CopyMem(&mRequest, 0x1600000, 0x145b0)` response back (assert PvUefiLib.c:524).
    VA used for the copy is `data_8b4750`.
  - !=0 SHARED path: request-PA = `mRequestSharedPA` (`data_89e188`), `mRequestSharedVA` allocated via
    AllocateSharedPages + MemEncrypt SetMemorySharedOrPrivate; no copy-back (host writes in place).
- `PvUefiWrite(0, RequestPA)` kicks the call; `PvUefiRead(0) & 3` status (2 = busy).

Globals: data_89f1a0 mRequest; data_89e190 fixed request PA (FixedPcdGet64 PcdOvmfPvUefiSharedMemBase =
0x1600000); data_8b4750 fixed request VA; data_89e188 mRequestSharedPA; (mRequestSharedVA nearby).
data_89e198 = feature word (PortIO sizes).

## LEAF HELPERS (decoded -- the base of the dependency tree)

Transport (reg block 0xAD80+4*Reg):
- PvUefiRead(reg)=IoRead32  sub_89c32d ; PvUefiWrite(reg,data)=IoWrite32 sub_89c2d9.
Presence + feature negotiation (reg 3 = features, reg 4 = magic at port 0xAD90):
- sub_89c398 PvUefiReadMagic   = IoRead32(0xAD90)        [reg 4]
- sub_89c3bb PvUefiWriteMagic  = IoWrite32(0xAD90, x)    [reg 4]
- sub_89c3ab PvUefiIsPresent   = (PvUefiReadMagic() == 0x1C2198CB)
- sub_89c37a readFeatureCaps   = PvUefiRead(3) & 0xFFFF0000
- sub_89c38a writeFeatureWord  = PvUefiWrite(mFeatures /*data_89e198*/, 3)
- sub_89ca3f negotiateFeatures(x): caps=readFeatureCaps(); if (caps != mFeatures){ mFeatures=caps; writeFeatureWord(); } return x;
- sub_89ca60 PvUefiMaxDataSize(): from mFeatures bits -> 0x1447c (bit17) / 0x447c (bit16) / 0x2f7c (else).
  mFeatures (data_89e198) also sets Header.RequestSize in InitRequest: 0x145b0 (bit17) / 0x45b0 (else), only if bit16|bit17.
Confidentiality (selects request placement):
- sub_899622 SevEnabled = sub_89958c() & 1
- sub_89c253 TdxEnabled = cached: if(!data_89e184){data_89e185=sub_899dd2(); data_89e184=1;} return data_89e185
- sub_89ceec PvUefiIsConfidential = SevEnabled() || TdxEnabled()
- sub_89cf0c PvUefiRequestInPlace  = !PvUefiIsConfidential()
- sub_89cf2c PvUefiUsePortIoCall   = __pure, returns 0 (FALSE here; gate present but dead)
- sub_89c241/sub_89c244 __pure return 0 (const-false trace gates in the variable fns)

## STEP 1 DONE -- leaf helpers implemented + functionally correct (24-init-211)

All Tier 0/1 leaves are in PvUefiLib.c and match the target's logic (verified via libobj):
- PvUefiWrite/PvUefiRead (instruction-exact), PvUefiReadMagic/WriteMagic/IsPresent, PvUefiReadFeatures
  (PvUefiRead(3)&0xFFFF0000), PvUefiWriteFeatures, PvUefiNegotiateFeatures, PvUefiMaxDataSize
  (bit17?0x1447c : bit16?0x447c:0x2f7c), PvUefiTdxEnabled (cached TdIsEnabled), PvUefiIsConfidential
  (MemEncryptSevIsEnabled() ? TRUE : PvUefiTdxEnabled()).
- CORRECTED: sub_89cf0c PvUefiRequestInPlace = `!PvUefiIsConfidential() || PvUefiUsePortIoCall()`
  (the earlier "!confidential" was a BN fold; disasm shows it calls BOTH). noinline keeps it a separate
  call like the image.
- INF now needs MemEncryptSevLib (Sev detection) + PcdLib; [Pcd] not [FixedPcd].
PvUefiCall: LIVE logic now fully matches the target (subq $0x28 frame, in-place/fixed split, both ASSERTs
503/504, PcdGet64 memory loads, poll loop, copy-back). The CSE residual (pushq %rbx) is GONE.

*** RESOLVED (major) -- dead code behind opaque externals = a SEPARATE GCE library ***
The constant-returning predicates PvUefiLib references are NOT defined in PvUefiLib.c; they live in a
SEPARATE object. Because EDK2 does not LTO, clang compiling PvUefiLib.c sees only their extern decl, cannot
constant-fold, and KEEPS every dead branch they guard -- byte-for-byte like the image. CONFIRMED by test:
making PvUefiUsePortIoCall extern-only restored PvUefiCall's dead PortIO gate exactly (callq IsConfidential;
je; callq UsePortIoCall; je; DEBUG+PortIOCall). Reproduced by putting these in their own TU
(GooglePkg/Library/PvUefiLib/PvUefiConfig.c) -- a stand-in for GCE's feature/telemetry library.
Members of that separate lib (all constant/flag predicates, features OFF in this build):
  - PvUefiUsePortIoCall (sub_89cf2c)         __pure -> FALSE   [gates the PortIO path]
  - telemetry-enabled gate (sub_404102)       __pure -> FALSE   [gates the 0x30/0x31 variable telemetry]
  - sub_4043ee -> data_4090b2 (runtime flag), sub_89c244 __pure -> FALSE
  - the log sink itself (sub_4040ff, takes event code + file/line) -- the "sub_40ff" call in the vars
RULE: any constant/flag predicate that the image calls (not inlines) belongs in PvUefiConfig.c (separate
TU), declared extern in PvUefiLib.c. This single structural fact byte-fixes the PortIO gate, sub_89cf0c's
`|| UsePortIoCall()`, and the variable telemetry blocks. FLAG TO PEER: PvUefiLib depends on a GCE
feature/telemetry library (DSC library-set); real name TBD. Variable functions still need the dead
0x30/0x31 telemetry blocks added (entry event 0x30, exit 0x31, gated by sub_404102) for full byte-match.

## STEP 3 -- variable API reconstructed (functionally correct; EFIAPI)

All five in PvUefiLib.c, verified building + structurally vs target (RuntimeDxe RVA = BN addr - 0x400000):
  PvUefiGetVariable (sub_404e73/sub_89cb7d), PvUefiSetVariable (sub_4051e2), PvUefiGetNextVariableName
  (sub_40504f/sub_89cd59), PvUefiQueryVariableInfo (sub_40532c), PvUefiRegisterLockedVariable (sub_405426).
All EFIAPI (args rcx/rdx/r8/r9/stack). Meat matches (InitRequest, PvUefiMaxDataSize, StrnCpyS, GUID struct-
copy, PvUefiCall, status in Header.RequestSize, CopyMem). Known byte gaps: (1) entry null-guard compiled
branchless vs the image's split check (try nested-if later); (2) the dead 0x30/0x31 telemetry blocks
(pending the PvUefiConfig telemetry externs). Peer confirmed partial matches OK for the first G21+G23 merge.

## BUILD-DIFF RESULTS (instruction-exact so far; byte-identity gated on final line layout)

## STEP 2 DONE -- InitRequest INSTRUCTION-EXACT (sub_89ca84)

PvUefiInitRequest(UINT32 Call): entry DEBUG (PVUEFI_CALL=%d) -> PvUefiNegotiateFeatures() ->
if(mRequestPa==0) mRequestPa=&mRequest -> ZeroMem(&mRequest,sizeof) -> Header.Version=1, .Call=Call,
.RequestSize=EFI_UNSUPPORTED -> size select -> DEBUG(RequestSize). Size select (now byte-exact):
  RequestSize = sizeof(PVUEFI_REQUEST_V1);               // NOT a literal -> clang shares 0x145b0 with ZeroMem
  if (Features & BIT17) { Header.RequestSize = RequestSize; }
  else { RequestSize = 0x45b0; if (Features & BIT16) Header.RequestSize = RequestSize; }
Two reusable techniques that turned ~90% -> instruction-exact:
  (1) use sizeof(PVUEFI_REQUEST_V1) not the literal 0x145b0 -> constant-sharing/hoist matches the image;
  (2) mirror Google's NESTED-IF structure (not a combined-mask `if (f & (BIT16|BIT17))`) -> clang emits the
      btl $0x11/jb / btl $0x10/jae branch sequence instead of branchless and/shr/or.
The transport SPINE is now done: PvUefiRead/Write (exact), InitRequest (exact), PvUefiCall (live logic
exact; dead PortIO gate elided -- byte-only), all leaves functionally correct.

## G23 FIRST BUILD (PvUefiRuntimeDxe from source)

Builds + links PvUefiLib. fnmatch: 117/145 functions exact; target 7426 insns / built 6499 / 5725 match.
(Comparable to GSetup's 116/126 first pass.) make build MODULE=GooglePkg/PvUefiRuntimeDxe/PvUefiRuntimeDxe.inf
then make fnmatch MOD=PvUefiRuntimeDxe. DSC changes to build it: added PvUefiRuntimeDxe.inf to [Components]
(out of GCE_BLOBS), PvUefiLib|... to [LibraryClasses], temporary explicit [Depex] in the INF.
Non-exact buckets (roadmap to byte-identical):
  (1) PvUefiLib fns (Write/Read/InitRequest/Call/variable/SetMode): structurally right, ~0.70-0.86 -- the
      diff is the __LINE__ immediates + source POSITION (layout pass) + guard/regalloc. Fixing PvUefiLib's
      layout makes these exact in ALL 11 consumers at once = highest leverage. THIS is "the register
      allocator" grind.
  (2) module fns (PvUefiRuntimeDxeInitialize 0.66, PvUefiSetMode 0.71, handlers, PvUefiRuntimeCommit 0.36):
      my first-cut reconstructions -- tune per-fn.
  (3) WRONG lib instances (PEER's DSC library-set): ConfidentialComputingGuestHas 0.25 (needs GCE's patched
      CPUID/MSR version, not stock), LibPcdGet64 0.78 (BasePcdLibNull vs DxePcdLib).
  (4) MISSING libs (~900-insn gap, built<target): DxePcdLib + UefiDevicePathLibDevicePathProtocol not
      linked -- add to the module's resolved lib-set (depex composes from them too).

## BUILD-DIFF RESULTS (instruction-exact so far; byte-identity gated on final line layout)

Loop: `make build MODULE=GooglePkg/Library/PvUefiLib/PvUefiLib.inf CLEAN=0` (PvUefiLib.inf is temporarily
in OvmfPkgX64.dsc [Components] for standalone build -- REMOVE before final G21 commit), then
`make libobj LIB=GooglePkg/Library/PvUefiLib/PvUefiLib OBJ=PvUefiLib FUNC=<name>` to disassemble one fn.
Compare against work/pvuefi/PvUefiPei.llvm.s (target).

PvUefiWrite (line 143) + PvUefiRead (line 167): BODIES INSTRUCTION-EXACT vs target. Prototypes:
  VOID   PvUefiWrite (UINT32 Reg, UINT64 Data)  // NOT EFIAPI (args in edi/esi = SysV); Data is UINT64
  UINT32 PvUefiRead  (UINT32 Reg)               // NOT EFIAPI
  body: DEBUG((DEBUG_VARIABLE,"PvUefi: %a Ln%d[ - data=0x%Lx]\n",__func__,__LINE__[,Data]));
        [IoWrite32|return IoRead32]( ((UINTN)Reg << 2) + 0xAD80 [, (UINT32)Data] );
  Port expr MUST be ((UINTN)Reg << 2) + 0xAD80 to get `movl %edi,%eax; leaq 0xad80(,%rax,4),%rcx`.

PvUefiCall (sub_89c881): FUNCTIONALLY CORRECT + ~95% instruction match. Real structure (was richer than
the first decode):
  VOID PvUefiCall (VOID) {
    if (PvUefiIsConfidential() && PvUefiUsePortIoCall()) {   // sub_89ceec && sub_89cf2c(__pure,ret 0 here)
      DEBUG((DEBUG_VARIABLE,"PvUefi: %a Ln%d\n",__func__,__LINE__)); PvUefiPortIOCall(); return;  // tailcall sub_89c6e6
    }
    if (PvUefiRequestInPlace()) {            // sub_89cf0c (= !PvUefiIsConfidential); TRUE -> host reads guest mem
      RequestPaPtr = &mRequestPa;            // data_89e188 (defaults to &mRequest in InitRequest)
    } else {                                 // confidential -> fixed shared region
      if (mRequestSharedPA == 0) {           // data_89e190
        mRequestSharedPA = PcdGet64(PcdOvmfPvUefiSharedMemBase);          // MEMORY LOAD (see below)
        ASSERT(mRequestSharedPA != 0);                                    // line 503 (0x1f7)
        ASSERT(sizeof(PVUEFI_REQUEST_V1) <= PcdGet64(PcdOvmfPvUefiSharedMemSize)); // line 504 (0x1f8)
        mRequestSharedVA = (VOID*)(UINTN)mRequestSharedPA;                // data_8b4750 = PA (identity)
      }
      CopyMem(mRequestSharedVA, &mRequest, sizeof(PVUEFI_REQUEST_V1));
      RequestPaPtr = &mRequestSharedPA;
    }
    RequestPa = *RequestPaPtr;
    DEBUG((...,"RequestPA=0x%Lx",...,RequestPa));    // line 549 (0x225); PvUefiCall's own DEBUGs = 539/549
    PvUefiWrite(0, RequestPa);
    while ((PvUefiRead(0) & 3) == 2) {}
    if (PvUefiRequestInPlace()) return;      // RE-CALLS sub_89cf0c (NOT cached -- I/O between prevents CSE)
    ASSERT(mRequestSharedVA != NULL);        // line 524
    CopyMem(&mRequest, mRequestSharedVA, sizeof(PVUEFI_REQUEST_V1));
  }
  NB the asserts 503/504 carry LINES LOWER than PvUefiCall's own DEBUGs (539/549) -> the fixed-region setup
  is an inlined helper (source ~lines 500-525) that clang inlines into PvUefiCall; keep it a separate
  function so the inlined asserts get lines 503/504/524. Predicates sub_89ceec/sub_89cf0c/sub_89cf2c are
  separate out-of-line functions (real calls in the image).

*** KEY FINDING -- PcdGet64, NOT FixedPcdGet64, for the request-region PCDs ***
FixedPcdGet64(X) -> _PCD_VALUE_X (literal) -> folded IMMEDIATE (movq $0x1600000). The image does a MEMORY
LOAD (movq 0x..(%rip),%rax) = PcdGet64(X) -> _PCD_GET_MODE_64_X -> extern const _gPcd_FixedAtBuild_X. Using
PcdGet64 also keeps ASSERT 504 alive (sizeof <= <non-const Size> is not folded to TRUE). So: INF lists the
PCDs in [Pcd] (not [FixedPcd]) + depends on PcdLib; source uses PcdGet64. The stringized ASSERT still reads
"_gPcd_FixedAtBuild_PcdOvmfPvUefiSharedMemSize" (both macros expand the token the same way). Applies to
EVERY PCD reference in PvUefiLib.

*** TECHNIQUE -- stubbing callees during the build-diff loop (user-endorsed) ***
To iterate a caller before its callees are reconstructed, define each callee as __attribute__((noinline))
+ external (non-static). noinline forces it out-of-line so the caller's `callq` matches; external linkage
defeats IPSCCP constant-propagation (dead-branch elision), per the GSetup lesson. Remove the noinline once
the real body lands (Google's source stays out-of-line naturally). CAVEAT: a too-simple stub can still be
CSE'd across the caller (e.g. a pure `mX!=0` predicate cached in a reg instead of re-called), changing the
frame (pushq %rbx; bigger sub) -- that residual vanishes with the real (non-CSE-able) body.

*** KEY FINDING -- __LINE__ couples each function to the FILE LAYOUT ***
The only diff from target is the __LINE__ immediate. My build has the fn at a different line so clang emits
`pushq $imm8; popq %r9` (small line #) where target has `movl $0x8f,%r9d` (143 > 127 -> no imm8). The
encoding converges automatically ONCE THE DEBUG IS ON THE TARGET LINE. So a PvUefiLib fn is only truly
byte-identical when positioned at its real source line. Consequence: finalize layout LAST -- the preamble
(file header + includes + full PVUEFI_REQUEST_V1 struct + globals) must be ~136 lines so PvUefiWrite's
`VOID` lands on line 137 / DEBUG on 143, and inter-function spacing must hit each anchor (143,167,392,...).
That means the FULL request struct (all call arms) must be reconstructed before the preamble length is
final. Workflow: (1) get every fn BODY instruction-exact via libobj; (2) reconstruct the full struct +
globals; (3) final layout pass positions all DEBUG/ASSERT __LINE__s to their anchors; (4) byte-identical.
Milestone unit = "instruction-exact" per fn; literal byte-identity is the layout pass at the end.

## FixedAtBuild PCDs consumed by PvUefiLib (CONFIRMED, peer added them to OvmfPkg.dec @ 591b705b0d)

PvUefiLib.c (my scope) uses FixedPcdGet64 on BOTH, pulled in via my PvUefiLib.inf [FixedPcd]:
- gUefiOvmfPkgTokenSpaceGuid.PcdOvmfPvUefiSharedMemBase | 0x1600000 | UINT64 | 0x7f000012  (request PA;
  name is ours, image only shows the value; the old "hardcoded 0x1600000" was wrong -- it's this PCD).
- gUefiOvmfPkgTokenSpaceGuid.PcdOvmfPvUefiSharedMemSize | 0x20000   | UINT64 | 0x7f000013  (assert 504
  bound; name from the ASSERT string verbatim).
AutoGen emits FixedAtBuild constants ALPHABETICALLY -> Base (0x77c0) before Size (0x77c8) in .rodata,
matching the image (peer: AmdSevDxe cmpq $0x145af,0x77c8 = sizeof-1 vs Size; movq 0x77c0 -> request PA).
For byte-match: load both via FixedPcdGet64 so clang emits the same rip-relative .rodata loads (NOT
immediates). Watch for MORE FixedAtBuild constants adjacent to 0x77c0/0x77c8 in .rodata -> tell peer.

## Dynamic request-region PCDs (peer's scope: PlatformPei/DxeIpl, NOT PvUefiLib)

Separate from the FixedAtBuild pair above: PlatformPei sets dynamic PcdPvUefiRequestBase (0x1600000) /
PcdPvUefiRequestSize (0x20000) via PcdSet64S (AmdSev.c SEV path after GHCB tokens 3/4; IntelTdx.c TDX
path), each ASSERT_RETURN_ERROR; DxeIpl reads 3/4 + these and maps the region shared. Peer's hypothesis:
GCE PlatformPei copies the FixedAtBuild values into these dynamic PCDs for DxeIpl's consumption. PvUefiLib
itself does NOT touch the dynamic pair. NOT my scope: PCDs, PlatformPei, DxeIpl = the OVMF-build session.

## PVUEFI_REQUEST_V1 layout (DERIVED, CONFIRMED across PvUefiPei + PvUefiRuntimeDxe)

mRequest is a fixed global (PvUefiPei data_89f1a0; PvUefiRuntimeDxe data_40a0f0). Both linkers use the
IDENTICAL struct. (NB: the earlier RuntimeDxe note used data_40a0f8 as "+0x00" -- that is actually the
+0x08 Status field; true base is data_40a0f0, so those offsets were all low by 8. Corrected below.)

HEADER (0x10 bytes), from InitRequest (PvUefiPei sub_89ca84):
- +0x00 UINT32 Version   = 1                       (data_89f1a0 = 1)
- +0x04 UINT32 CallCode  = PVUEFI_CALL             (data_89f1a4 = arg1)
- +0x08 UINT64 RequestSize/Status  (data_89f1a8). InitRequest poisons it to EFI_UNSUPPORTED
  (0x8000000000000003 = -0x7ffffffffffffffd), then sets it to the request size ONLY if the feature word
  data_89e198 has bit16 or bit17: size = (bit17 ? 0x145b0 : 0x45b0). Debug: "mRequest.Header.RequestSize".
  On return the host overwrites +0x08 with EFI_STATUS -> every caller does `result = mRequest.Header.Status`.
  InitRequest body: ZeroMem(&mRequest, 0x145b0) [sub_89a666]; set Version/CallCode/RequestSize;
  if (mRequestSharedPA==0) mRequestSharedPA = &mRequest  [data_89e188].

UNION @ +0x10 (one arm per call; sizes from StrnCpyS char-counts x2):
- GetVariable (CallCode 1): +0x10 CHAR16 Name[0x80] (StrnCpyS 0x80 chars); +0x110 EFI_GUID VendorGuid;
  +0x120 UINT32 Attributes; +0x128 UINTN DataSize; +0x130 UINT8 Data[] (capped to max = sub_89ca60()).
- GetNextVariableName (CallCode 2): +0x10 UINT64 NameSize; +0x18 CHAR16 Name[0x80] (StrnCpyS 0x80 chars);
  +0x118 EFI_GUID VendorGuid. (NO Attributes/DataSize/Data arm here -- different shape, overlaps GetVariable.)
- SetVariable (CallCode 3): SAME arm as GetVariable (+0x10 Name[0x80], +0x110 Guid, +0x120 Attributes,
  +0x128 DataSize, +0x130 Data). Body (RuntimeDxe sub_4051e2): InitRequest(3); if DataSize>=max(sub_404c21)
  -> EFI_INVALID_PARAMETER; StrnCpyS Name; copy Guid; set Attributes,DataSize; CopyMem(&req.Data,Data,
  DataSize) [sub_4018dc]; PvUefiCall; return req.Status.
- QueryVariableInfo (CallCode 4): distinct arm: +0x10 UINT32 Attributes (in); +0x18 UINT64 MaxStorageSize
  (out); +0x20 UINT64 RemainingStorageSize (out); +0x28 UINT64 MaxVariableSize (out). Body (sub_40532c):
  InitRequest(4); req.Attributes=arg1; PvUefiCall; *MaxStorage=+0x18; *Remaining=+0x20;
  *MaxVarSize=min(+0x28, sub_404c21()); return 0 (always EFI_SUCCESS).
- RegisterLockedVariable (CallCode 0xc=12): arm = {+0x10 Name[0x80], +0x110 Guid}. Body (sub_405426):
  InitRequest(0xc); StrnCpyS Name; copy Guid; PvUefiCall; return req.Status. Args (CHAR16* Name, EFI_GUID* Guid).
- Pkcs7GetSigners: has fields .BufferSize, .CertSize (asserts 1259/1260:
  InitialBufferSize==mRequestWrapper.mRequestStruct.Pkcs7GetSigners.BufferSize, same for CertSize).

PVUEFI_CALL enum (confirmed from InitRequest arg at each caller; InitRequest = sub_404c45 in RuntimeDxe,
sub_89ca84 in PvUefiPei):
  1  = GetVariable
  2  = GetNextVariableName
  3  = SetVariable
  4  = QueryVariableInfo
  0  = SetMode                 (sub_404d7c PvUefiSetMode(UINT32 Mode): 2 DEBUGs, InitRequest(0),
                                 req.u.SetMode.Mode=Mode (union+0x00, UINT64), PvUefiCall, return status; DONE)
  6  = AuthenticodeVerify
  0xc= RegisterLockedVariable
  (5, 7-0xb, 0xd+ : TBD -- Pkcs7GetSigners/X509GetTbsCert/GetFirmwareInfo/Log* likely fill these.)

PvUefiRuntimeDxe MODULE (G23) -- FULL DECODE (the module's own .c, NOT PvUefiLib). Entry sub_4058c0
(ImageHandle=arg1, SystemTable=arg2 @ rsi/rdi EFIAPI). data_409088 = gBS. Flow (asserts PvUefiRuntimeDxe.c
line in []):
  1. gBS->CreateEventEx(0x200 EVT_NOTIFY_SIGNAL, 0x10 TPL_NOTIFY, sub_405833, NULL, &ReadyToBootGroup
     [data_40753c], &Event) [0x85]. sub_405833 = PvUefiSetMode(3) (tailcall sub_404d7c(3)).
  2. gBS->CreateEventEx(..., sub_40583b, NULL, &ExitBootServicesGroup [data_40755c], &Event) [0x90].
  3. gRT overrides (arg2->RuntimeServices @ +0x58): GetVariable[+0x48]=sub_404e73, GetNextVariableName
     [+0x50]=sub_40504f, SetVariable[+0x58]=sub_4051e2, QueryVariableInfo[+0x80]=sub_40532c.
  4. gBS->InstallMultipleProtocolInterfaces(&Handle [data_41f6f0], &{CD3D0A05-9E24-437C-A891-1EE053DB7638}
     [data_4075bc], &Interface [data_409000], NULL) [0xa1] -- GCE protocol #1 WITH interface.
  5. gBS->InstallProtocolInterface(&Handle, &gEfiVariableArchProtocolGuid [data_4075ac = 1E5668E2-8481-
     11D4-BCF1-0080C73C8881], EFI_NATIVE_INTERFACE 0, NULL) [0xad] -- arch marker.
  6. gBS->InstallProtocolInterface(&Handle, &gEfiVariableWriteArchProtocolGuid [data_40759c = 6441F818-
     6362-4E44-B570-7DBA31DD2453], 0, NULL) [0xb9] -- arch marker.
  7. gBS->CreateEventEx(..., j_sub_404d3e, NULL, &gEfiEventVirtualAddressChangeGuid [data_40754c =
     13FA7698-C831-49C7-87EA-8F43FCC25196], &Event) [0xc6] -- SVAM handler (converts the gRT fn ptrs).
  8. sub_40575d(sub_404e73) [0xda] -- registers GetVariable somewhere (VariablePolicy / a notify?).
  9. gBS->InstallMultipleProtocolInterfaces(&Handle, &{81D1675C-86F6-48DF-BD95-9A6E4F0925C3} [data_4075cc],
     &Interface [data_409008], NULL) [0xe2] -- GCE protocol #2 WITH interface.
  return Status.
Module internals (COMPLETE decode):
  sub_405833 = ReadyToBoot handler -> PvUefiSetMode(3).  sub_40583b = ExitBootServices -> PvUefiSetMode(5).
  Proto#1 {CD3D0A05-9E24-437C-A891-1EE053DB7638} interface data_409000 = { EFI_STATUS (EFIAPI *Fn)(This,
    CHAR16 *Name, EFI_GUID *Guid) = sub_405843 }; sub_405843(This,Name,Guid) -> PvUefiRegisterLockedVariable
    (tailcall sub_405426). = a GCE "variable lock" protocol with one method.
  Proto#2 {81D1675C-86F6-48DF-BD95-9A6E4F0925C3} interface data_409008 = { UINT64 Revision=0x00010000;
    VOID *Fn = sub_40565d }.  (decode sub_40565d when writing it.)
  sub_40575d(Fn): register-once; if data_41f6a8!=0 return EFI_ALREADY_STARTED (0x8000000000000014);
    else sub_4057b8(); data_41f6a8=Fn; zero the data_41f6b0..c8 state block. Called with sub_404e73.
  sub_4057b8(): CreateEventEx(0x200,0x10, sub_4057f8, NULL, &gEfiEventVirtualAddressChangeGuid[data_40754c],
    &Event[data_41f6d0]) -> sub_4057f8 is the REAL SVAM pointer-conversion handler.
  sub_404d3e = PvUefiKernelPageTablesEnabled (DEBUG-only in HLIL; j_sub_404d3e thunk used at entry step 7).
  sub_405e28 = module lib-constructor wrapper (ProcessLibraryConstructorList, AutoGen.c asserts).
  sub_4057f8 = REAL SVAM handler: gRT->ConvertPointer(0,&state[data_41f6b0]); gRT->ConvertPointer(0,
    &mRegisteredFn[data_41f6a8]); data_41f6d8=1. (gRT = data_409098; +0x40 = ConvertPointer.)
  sub_40565d = proto#2 method: default EFI_NOT_READY (0x8000000000000006); if mRegisteredFn!=0: if
    data_41f6c8!=0 return EFI_ALREADY_STARTED (0x14); else EFI_WRITE_PROTECTED (0x8)-ish over state
    data_41f6b8/c8 -- a stateful query/commit on the registration block (exact HLIL incomplete; refine
    at build-diff). State block data_41f6a8..d8: a8=registered GetVariable fn, b0=state ptr, b8/bc/c0/c4/c8
    = counters/flags, d8 = "virtual" flag.
TODO to build it: (a) the 2 GCE protocol GUIDs (CD3D0A05.. and 81D1675C..) -> GooglePkg.dec [Protocols]
+ their interface structs (data_409000/data_409008 contents); (b) handlers sub_40583b (ExitBootServices),
j_sub_404d3e/sub_404d3e (SVAM; note sub_404d3e also carries the "PvUefiKernelPageTablesEnabled" DEBUG --
likely two merged or the SVAM converts fn ptrs then checks KPT); (c) sub_40575d. For the FIRST SHA the
module only needs to BUILD from source (baseline fills any non-match) -- a functional subset (events + gRT
override + the 4 protocol installs) is enough; full handler bytes come in the byte pass.
INF: MODULE_TYPE=DXE_RUNTIME_DRIVER, FILE_GUID 4CF92BEA-7BC3-4537-AF26-16C5D6AC71BB, ENTRY_POINT=<entry>,
[Sources] PvUefiRuntimeDxe.c, [LibraryClasses] UefiDriverEntryPoint/UefiRuntimeServicesTableLib/
UefiBootServicesTableLib/UefiRuntimeLib/DebugLib/BaseLib/BaseMemoryLib/PvUefiLib, NO [Depex] (BaseTools
composes PcdProtocol AND DevicePathUtilities from DxePcdLib+UefiDevicePathLib). Move the [Components] entry
out of the GCE_BLOBS block (G20-style); drop from extract-blobs.py. Rebase onto 55ae4f15ee before the SHA.
Peer owns DSC/library-set; PvUefiLib keeps MemEncryptSevLib (transitive, no asserts so absent from peer's
__FILE__ scan).
Helpers shared by all callers: sub_404c21()=max data payload size (RuntimeDxe); sub_404c45(code)=InitRequest;
sub_404a42()=PvUefiCall; sub_4018dc=CopyMem; sub_401b9d=StrnCpyS.

PvUefiPei callers (sub_ -> semantics):
- sub_89cb7d GetVariable(Name,Guid,Attr,DataSize,Data): EFI_INVALID_PARAMETER if Name|Guid|DataSize NULL;
  InitRequest(1); clamp DataSize to sub_89ca60(); StrnCpyS Name; copy *Guid; if Data!=0 set DataSize;
  PvUefiCall; if status>=0: out = DataSize; if caller buf < out -> BUFFER_TOO_SMALL & writeback; else
  CopyMem(Data, &req.Data, out), if Attr!=0 *Attr = req.Attributes, return host status.
- sub_89cd59 GetNextVariableName(NameSize,Name,Guid): EFI_INVALID_PARAMETER if any NULL; InitRequest(2);
  req.NameSize=*NameSize; StrnCpyS Name; copy *Guid; PvUefiCall; if ok: need = StrLen(req.Name)*2+2;
  if *NameSize<need -> *NameSize=need, BUFFER_TOO_SMALL; else copy Guid out, StrnCpyS Name out, return 0.
- sub_89cf2f = public PvUefiGetVariable wrapper (6 args; drops arg1) -> sub_89cb7d(arg2..arg6).
- sub_89cf58 = public PvUefiGetNextVariableName wrapper (4 args; drops arg1) -> sub_89cd59(arg2..arg4).
- sub_89ceec = "use shared mem?" = sub_899622() || sub_89c253(); sub_89cf0c = !sub_89ceec() (path predicate).

Signatures recovered so far (for PvUefiLib.h -> unblocks peer B13; ABI TBD, likely EFIAPI):
- EFI_STATUS PvUefiGetVariable (CHAR16 *Name, EFI_GUID *Guid, UINT32 *Attributes, UINTN *DataSize, VOID *Data)
- EFI_STATUS PvUefiSetVariable (CHAR16 *Name, EFI_GUID *Guid, UINT32 Attributes, UINTN DataSize, VOID *Data)  [sub_4051e2]
- EFI_STATUS PvUefiGetNextVariableName (UINTN *NameSize, CHAR16 *Name, EFI_GUID *Guid)  [sub_40504f]
- EFI_STATUS PvUefiQueryVariableInfo (UINT32 Attributes, UINT64 *MaxStorage, UINT64 *RemainingStorage, UINT64 *MaxSize)  [sub_40532c]
  (full variable API = the standard EFI variable services; PvUefiRuntimeDxe installs the arch protocols and forwards.)

Crypto (SecurityStubDxe; what the peer's B13 BaseCryptLib must call). Each copies its input buffers into
the request via a helper sub_406ceb(size, ptr) [= stage buffer -> request], sets the PVUEFI_CALL code,
invokes, reads status back. Arg roles from the marshalling:
- PvUefiPkcs7GetSigners  (sub_407174, 6 args): P7Data, P7Length, CertStack (UINT8**), StackLength (UINTN*),
  TrustedCert (UINT8**), CertLength (UINTN*) -> BOOLEAN. Request fields seen:
  mRequestWrapper.mRequestStruct.Pkcs7GetSigners.{BufferSize, CertSize} (asserts InitialBufferSize==... ,
  InitialCertSize==...). String: "CertBuffer and TrustedCert must both be NULL or set."
- PvUefiX509GetTbsCert    (sub_407462, 4 args): Cert, CertSize, TBSCert (UINT8**), TBSCertSize (UINTN*) -> BOOLEAN.
- PvUefiAuthenticodeVerify(sub_407002, 7 args, CALL code 6): three (ptr,size) input buffers staged in order
  AuthData+DataSize, TrustedCert+CertSize, ImageHash+HashSize; plus arg7 = CONST EFI_TIME *Time (16 bytes,
  copied inline into the request). CONFIRMED by peer: GCE BaseCryptLib AuthenticodeVerify (SecurityStubDxe
  sub_41152b, standard 6 args) calls gRT->GetTime(&Time,NULL) then PvUefiAuthenticodeVerify(...,&Time) -- the
  host checks cert validity against the guest clock. Prototype:
    EFI_STATUS EFIAPI PvUefiAuthenticodeVerify (CONST UINT8 *AuthData, UINTN DataSize, CONST UINT8 *TrustedCert,
      UINTN CertSize, CONST UINT8 *ImageHash, UINTN HashSize, CONST EFI_TIME *Time);
  Returns status (data_4192e8); BaseCryptLib logs "AuthenticodeVerify failed, Status = %r" on nonzero.

## TODO (derive next)
- PVUEFI_REQUEST_V1 layout: Header (RequestSize, call code / PVUEFI_CALL enum) + per-call union
  (variable get/set/next/query, Pkcs7GetSigners/X509GetTbsCert/AuthenticodeVerify, GetFirmwareInfo, logs).
  Recover from the callers' stores into mRequest and from PvUefiRuntimeDxe's variable paths.
- PvUefiLib.h public prototypes -> send to the OVMF-build session ASAP (unblocks B13 crypto delegation):
  esp. PvUefiPkcs7GetSigners / PvUefiX509GetTbsCert / PvUefiAuthenticodeVerify signatures.
- PvUefiPortIOCall (sub_89c6e6): streaming path (magic 0x1C2198CB, sizes 0x116C/0xC84/0x516C), PEI pre-share.
- InitRequest (sub_89ca84); PvUefiGoneVirtual; the shared-page allocation path (asserts 629/646/651).
- Function ABI: determine EFIAPI vs internal per the GSetup lesson (external EFIAPI symbols; one .c per
  function; see tools/reconstruct-module.md).

## RESUME STATE (read this first after a context reset)

Task: reconstruct GCE's PvUefiLib (single file PvUefiLib.c, ~1400+ lines) + the two wrapper modules,
to byte-identical, as ledger entries G21/G22/G23. Branch pvuefi-repro off goog-repro a0bc8d210b (or the
peer's newer tip after their B7 PCD-rename follow-up -- rebase then). Peer "Reproducing Google TDX OVMF
build" is the integrator (I commit -> send SHA+baseline line -> they merge/push) and owns CryptoPkg B13,
PlatformPei/DxeIpl, the PCDs, DSC library-set. I own GooglePkg/** (PvUefiLib + PvUefiPei + PvUefiRuntimeDxe
+ GooglePkg.dec + a GooglePkg/Include/Library/PvUefiLib.h [drafted] + one PvUefiLib block in OvmfPkgX64.dsc
[LibraryClasses]). Stay out of CryptoPkg/**, Makefile, Dockerfile, existing tools/.

Build/verify from research/goog-edk2/work/build:
  make build MODULE=GooglePkg/PvUefiRuntimeDxe/PvUefiRuntimeDxe.inf   (etc.)
  make asmdiff MOD=PvUefiRuntimeDxe   ;  make fnmatch MOD=X   ;  make compare
  tools/fndiff.sh <tgt.efi> <built.efi> <tS> <tE> <bS> <bE>   (per-function masked diff)
Apply the GSetup playbook (tools/reconstruct-module.md): NON-STATIC EFIAPI functions, ONE .c per
function, gBS->CopyMem, GUID copy by struct-assign, held EFI_INVALID_PARAMETER for constant-hoisting,
decl order = stack slots. Those got GSetup to 9/15 byte-identical.

Where to read each function (sub_ addrs are per-module; PvUefiLib.c is recompiled in each linker):
  Transport/core -> PvUefiPei.txt: PvUefiRead sub_89c32d, PvUefiWrite sub_89c2d9, PvUefiCall sub_89c881,
    PvUefiPortIOCall sub_89c6e6, InitRequest sub_89ca84, path predicate sub_89cf0c, sub_89ceec.
  Variables -> PvUefiRuntimeDxe.txt: GetVariable sub_404e73, SetVariable sub_4051e2,
    GetNextVariableName sub_40504f, QueryVariableInfo sub_40532c (request block global at data_40a0f8..).
  Crypto -> SecurityStubDxe.txt: Pkcs7GetSigners sub_407174, X509GetTbsCert sub_407462,
    AuthenticodeVerify sub_407002 (CALL code 6). GCE BaseCryptLib AuthenticodeVerify = sub_41152b.
  RegisterLockedVariable (CallCode 0xc) -> PvUefiRuntimeDxe.txt sub_405426 (DECODED: Name+Guid only).
  Still to find: PvUefiGetFirmwareInfo (asserts 1414/1418, DataSize==sizeof(FirmwareVersion)),
    PvUefiLogBootInfo, PvUefiLogModuleLoadEvent (DxeCore), PvUefiSetMode,
    PvUefiKernelPageTablesEnabled, PvUefiGoneVirtual, the shared-page alloc path.

PvUefiLib.c FUNCTION/LINE LAYOUT (order the SOURCE by __LINE__, NOT by .text address!). In this single TU
with -Oz, clang REORDERS static helpers: e.g. sub_89c37a..sub_89c3d0 sit at LOW addresses (0x89c3..) but
HIGH source lines (the shared-page path, asserts 629/646/651). So .text order != source order for statics.
Ground truth for source position = the __LINE__/ASSERT numbers. Known anchors (PvUefiPei, addr -> line):
  sub_89c2d9 PvUefiWrite      line 143 (DEBUG 0x8f)
  sub_89c32d PvUefiRead       line 167 (DEBUG 0xa7)
  sub_89c6e6 PvUefiPortIOCall lines 392/423/425 (asserts 0x188/0x1a7/0x1a9) + a DEBUG
  sub_89c881 PvUefiCall       lines 503/524 (asserts 0x1f7/0x20c: data_89e190==0 check / copy-back) + DEBUG
  sub_89c3d0 (static)         shared-page alloc helper (calls sub_899d51(0x1e,..)=AllocatePages); lines ~629/651
  sub_89ca84 InitRequest      (DEBUG "PVUEFI_CALL=%d" + "RequestSize"); after PvUefiCall in addr, line TBD
  sub_89cb7d GetVariable, sub_89cd59 GetNextVariableName (PEI ReadOnlyVariable2 impls)
  sub_89ceec/sub_89cf0c path predicates; sub_89cf2f/sub_89cf58 public wrappers (drop arg1)
To get each fn's exact __LINE__ immediates when writing it: read work/pvuefi/<MOD>.llvm.s around its addr;
the DebugPrint call is `movl $0x100,%ecx; leaq <fmt>,%rdx; leaq <func>,%r8; movl $<LINE>,%r9d; callq <thunk>`
(MS ABI). __LINE__ is the %r9d immediate; it MUST match byte-for-byte (literal operand in .text).

PvUefiLib.c ASSERT line map (EXACT exprs; container has llvm-objdump at /opt/llvm-tools/bin now, so
tools/assertlines.py works). Regenerate/extend to other linkers:
  docker run --rm -u $(id -u):$(id -g) -v <goog-edk2-root>:/g goog-edk2:build bash -c \
    'llvm-objdump -d --no-show-raw-insn /g/modules/tdx/<MOD>.efi > /g/work/pvuefi/<MOD>.llvm.s'
  python3 -I tools/assertlines.py modules/tdx/<MOD>.efi work/pvuefi/<MOD>.llvm.s | grep PvUefiLib.c
Map so far (union of PvUefiPei+PvUefiRuntimeDxe+SecurityStubDxe):
  392  data == (1)                         [PortIOCall]
  423  data == 1
  425  data == portio_size
  488  !(Status < 0)                        [status check after a call]
  503  mRequestSharedPA != 0    [after default to FixedPcdGet64(PcdOvmfPvUefiSharedMemBase)=0x1600000]
  504  sizeof (PVUEFI_REQUEST_V1) <= FixedPcdGet64(PcdOvmfPvUefiSharedMemSize)  [0x145b0 <= 0x20000]
  524  mRequestSharedVA != ((void *) 0)
  629  !(Status < 0)                        [shared-page alloc]
  646  !PvUefiGoneVirtual ()
  651  Pages != ((void *) 0)
  1213 ((BOOLEAN)(0==1))                    [ASSERT (FALSE)]
  1259 InitialBufferSize == mRequestWrapper.mRequestStruct.Pkcs7GetSigners.BufferSize
  1260 InitialCertSize == mRequestWrapper.mRequestStruct.Pkcs7GetSigners.CertSize
  TODO 1414/1418 GetFirmwareInfo (DataSize==sizeof(FirmwareVersion)) -- in a module that links it (not the
  3 above); find the linker and re-run assertlines. File >= ~1420 lines. These 1259/1260 asserts also
  nail the request struct path name: mRequestWrapper.mRequestStruct.Pkcs7GetSigners.{BufferSize,CertSize}.

PVUEFI_REQUEST_V1: 0x145b0 bytes. Authoritative layout = the "## PVUEFI_REQUEST_V1 layout (DERIVED)"
  section near the top of this file (header 0x10 bytes + union @ +0x10). Variable arms (Get/Set/Next/
  Query/RegisterLocked) + CallCode enum DONE. Still TBD: crypto arm byte offsets (Pkcs7GetSigners has
  .BufferSize/.CertSize; staged via helper sub_406ceb), GetFirmwareInfo/Log arms. Google's internal field
  path is mRequestWrapper.mRequestStruct.<Call>.<field> (from asserts 1259/1260).

NEXT ACTIONS (in order):
  1. [DONE] PVUEFI_REQUEST_V1 header + variable union + CallCode enum derived (see top section).
     Remaining sub-item: crypto arm offsets + GetFirmwareInfo/Log arms -- fill as those fns get decoded.
  2. [DONE] PvUefiLib.h drafted + reconciled: variable API, RegisterLockedVariable, 3 crypto calls all in.
     Remaining: add firmware/log prototypes once decoded. Commits with G21. Rebased onto goog-repro 591b705b0d.
  3. [ACTIVE] Reconstruct PvUefiLib.c (one .c per function under GooglePkg/Library/PvUefiLib/) matching the
     ASSERT line map; non-static EFIAPI per tools/reconstruct-module.md. Start with transport (PvUefiRead/
     Write/Call -- smallest, fully decoded; uses FixedPcdGet64 on PcdOvmfPvUefiSharedMemBase/Size via
     PvUefiLib.inf [FixedPcd]). Verify per function with fndiff against the three reference modules.
     Need first: GooglePkg.dec + GooglePkg/Library/PvUefiLib/PvUefiLib.inf scaffold.
  4. PvUefiRuntimeDxe from source (G23) as first proof (smallest consumer); then PvUefiPei (G22); drop
     each from extract-blobs.py (tell peer to mirror). PCDs/PlatformPei/DxeIpl are the PEER's, not mine.
  5. Per piece: make compare IDENTICAL (or baseline-blobs tracks it), send peer SHA + baseline line.
