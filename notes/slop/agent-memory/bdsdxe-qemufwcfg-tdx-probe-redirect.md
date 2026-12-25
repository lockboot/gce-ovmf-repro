---
name: bdsdxe-qemufwcfg-tdx-probe-redirect
description: BdsDxe +0x80 was a spurious 3rd TDX-probe body (MemEncryptTdxIsEnabled); inverse-B94 module-local QemuFwCfgLib redirect to PvUefiTdxEnabled closes it byte-exact (G206)
metadata:
  type: project
  modified: 2026-12-25T00:33:00.097Z
---

BdsDxe's whole-module size excess (built .text 170176 vs target 170112 = +0x40, and .data
98176 vs 98112 = +0x40 CodeView-ripple downstream = +0x80 total at the efi: 269056 vs 268928) was
NOT register-seating. It was ONE spurious extra function body: our BdsDxe emitted THREE 43-byte
TDX-guest probe bodies (all identical shape `cmpb cache; je+7; mov cache,%al; ret; sub$0x28; call
probe; mov %al,cache; movb $1,cache; ret`): IsTdxGuest (IoLib), PvUefiTdxEnabled (PvUefiTdxProbeLib),
MemEncryptTdxIsEnabled (BaseMemEncryptTdxLib). The TARGET has only the first TWO. Our
MemEncryptTdxIsEnabled@0xa466 is spurious: its only callers are QemuFwCfgLib's InternalQemuFwCfgDmaBytes
(1 call) + QemuFwCfgInitialize (2), from `MemEncryptSevIsEnabled()||MemEncryptTdxIsEnabled()` at
QemuFwCfgDxe.c:90 and :447; at those SAME sites the image calls PvUefiTdxEnabled instead.

FIX (G206, verified byte-exact): inverse of lane2's B94 [[pvuefilib-object-split-design]]. B94 (Tcg2Dxe)
redirected PvUefiLib->MemEncryptTdxIsEnabled; here BdsDxe's one Td probe is PvUefiTdxEnabled, so redirect
QemuFwCfgLib->PvUefiTdxEnabled. NEW OvmfPkg/Library/QemuFwCfgLib/QemuFwCfgDxePvUefiTdxLib.inf = clone of
QemuFwCfgDxeLib.inf (new BASE_NAME + FILE_GUID) with only `[BuildOptions] *_*_*_CC_FLAGS =
-DMemEncryptTdxIsEnabled=PvUefiTdxEnabled`; [LibraryClasses] UNTOUCHED (symbol resolves at module link
from BdsDxe's existing PvUefiTdxProbeLib; the -D also renames the MemEncryptTdxLib.h prototype, so no
implicit-decl -- both are `BOOLEAN EFIAPI (VOID)`). Wire in OvmfPkgX64.dsc BdsDxe component block
<LibraryClasses>. Result: probes 3->2, MemEncryptTdxIsEnabled dropped (--gc-sections), .text + .data +
efi all EXACT vs target, InternalQemuFwCfgDmaBytes + QemuFwCfgInitialize byte-exact (were off only by
the probe call displacement). Module still DIFF (ndiff ~122k, first=0xa8 hdr: pre-existing header/
debug-dir + remaining register-seating residuals), but size is now exact.

MODULE-LOCAL is mandatory (lane2): the image diverges the Td probe PER MODULE -- byte-identical
AmdSevDxe/PlatformDxe KEEP a standalone MemEncryptTdxIsEnabled, so a global QemuFwCfgDxe.c source edit
would regress them. Cross-module scan (all 119 target modules, masked 43B probe pattern): NO module has
3 probe bodies (max 2); ours had 3 only in BdsDxe.

METHOD LESSONS (reusable):
- When a module is whole-size bigger but 577/583 funcmatch-EXACT (exact bodies are same-size), the
  excess is an UNCOUNTED piece: a tiny (<5-insn) extra/missing function, alignment, or non-function
  bytes -- NOT register-seating. Run tools/gapwalk.py <Module>: it tiles .text between placed-exact
  anchors and prints per-gap byte breakdowns (code[NB]/ret/nop/int3 + map-syms) where our gap != image
  gap. The biggest "our gap > img gap" gap localizes the extra bytes.
- Size a non-exact function ONLY via funcorder placed-exact brackets (next_exact_start -
  (prev_exact_start+prev_size) for an ISOLATED non-exact). nearest-retq and 24-byte-prefix-anchor both
  LIE on multi-return / no-padding functions (gave a bogus ParseCsv +166; real is ~0.99, +-few bytes).
- Count a duplicated function body across images with a masked-displacement regex (rip-rel disps and
  call target wildcarded); built vs target occurrence counts reveal an extra/missing copy directly.
- liveness.py (lane2): per-call callee-saved live-set diff ours vs target, with def/use-after source
  lines. DISCOUNT any flag whose use-after is "?" (phantom epilogue popq restores; reaching-def is
  address-order not CFG-correct). EmulateFallbackShim: only call#1 differs (rbx vs rsi), all 42 others
  identical => pure coloring permutation, size-neutral, parked.

AFTER G206 (size now exact), the remaining BdsDxe ndiff (~122k) is ONE internal link-order swap, NOT
codegen: the whole FallbackEmulationLib cluster (~7.6KB: FallbackEmulationEnabled, StrCaseCmp,
ReadDirectory, GetFileInfo, ReadFileToNewBuffer, OpenFile, FindBootCsv*, GetBootInfo, BuildCsvTargetPath,
CompareCsv, ParseCsv, ProcessCsv, EmulateFallbackShim) sits on the WRONG SIDE of
PvUefiQueryFallbackEmulation. Image order: GetFileInfo..[cluster]..PvUefiQueryFallbackEmulation..XenDetected
(PvUefiQuery LAST). Our order: FallbackEmulationEnabled, PvUefiQueryFallbackEmulation, [cluster],
XenDetected (PvUefiQuery EARLY, 2nd). Found via gapwalk's two swapped gaps (our gap 7628 after
PvUefiQuery vs img gap 6637 after GetFileInfo).
FIX ATTEMPTS: (1) override table CAN'T -- PvUefiQueryFallbackEmulation is in the SAME object
(FallbackEmulationLib.obj) as the cluster, nothing to reseat it against. (2) SOURCE emission-order FAILS
-- moving PvUefiQueryFallbackEmulation's definition to the END of FallbackEmulationLib.c (+forward decl,
file has no ASSERT/__LINE__) and rebuilding (obj mtime confirms recompile) still emits it 2nd in the .o;
all functions global; clang -Oz emits PvUefiQueryFallbackEmulation ADJACENT TO ITS ONLY CALLER
FallbackEmulationEnabled, not at its source position. So source def-order does NOT steer .text order for
this .o (contradicts a naive external=definition-order read; the caller-adjacency heuristic wins).
CORRECTION (supersedes the B81 "pair move" plan and the "drop the HOB fn" plan below): after lane4's
G178 (BdsDxe gates fallback on the host feature word via PvUefiFallbackEmulationSupported, NOT the HOB),
the image STILL KEEPS PvUefiQueryFallbackEmulation. Proof: at G206 (when FallbackEmulationEnabled called
PvUefiQuery) built was size-EXACT=target; G178 made FallbackEmulationEnabled call the feature word, so
PvUefiQuery lost its caller and our --gc-sections dropped it -> built -64 (268864 vs 268928). The image's
PvUefiQuery is at 0x1794e (after EmulateFallbackShim), UNCALLED (no caller anywhere), referencing the HOB
GUID at target 0x29720 -> it is RETAINED, not a behaviour (nothing reads the HOB data). FIX (lane3, in
tree, report+ask): (a) retain it -- move PvUefiQueryFallbackEmulation to END of FallbackEmulationLib.c
with __attribute__((used,retain)) (G176 SHF_GNU_RETAIN pattern); restores built=268928 exact. (b)
FallbackEmulationEnabled BYTE-EXACT: its one diff was the image's `xorl %eax,%eax` before the feature-word
call = the variadic/unprototyped-callee %al lever; change the local extern to
`PvUefiFallbackEmulationSupported ()` (unprototyped, as the image's decl was) -> caller emits xor eax,eax;
builds clean (no -Werror on K&R decl). ndiff 81185->75972. REMAINING (continue): PvUefiQuery seated 0x17911
vs 0x1794e (61B early -- symorder/emission item), and the non-exact cluster bodies (register seating).
B81 branch bc7716e3d7 is DEAD (superseded). LESSON: a function our build DCE's may be one the image RETAINS
(used,retain); check size-exactness BEFORE/AFTER a caller-rewire, and confirm the GUID/body is in the target
before "dropping" anything.

PROPOSED (pending lane1): split PvUefiQueryFallbackEmulation into its OWN lib (PvUefiTdxProbeLib pattern,
[[pvuefilib-object-split-design]]) so it's a separate object, then override-table seat it AFTER the cluster
for BdsDxe. FallbackEmulationLib has NO constructor (safe). This is the dominant BdsDxe layout blocker.

RESOLVED DIAGNOSIS (lane3, B81 reserved, NOT committed): the cluster order is NOT an object/override issue
(PvUefiQuery is in the same FallbackEmulationLib.obj as the cluster). The real layout picture, via a
delta(b-t) walk over all placed functions (funcorder) in image-address order:
  - delta is 0 (BYTE-ALIGNED) for every function from 0x240 up to PvUefiLib.
  - delta jumps to -31 AT PvUefiIsConfidential (PvUefiLib) and HOLDS -31 all the way down (through
    UefiBootManagerLib etc.). ORIGIN is in the PvUefiLib run: gapwalk shows after PvUefiWriteFeatures a
    ~5B function the image has and we LACK (our gap 0), PvUefiIsPresent ours +2, PvUefiGoneVirtual ours +2,
    summing to -31. This is PvUefiLib-owned (lane2/lane4), NOT FallbackEmulationLib.
  - at StrCaseCmp the delta jumps +86 (to +54) because ours puts the PvUefiQuery+FallbackEmulationEnabled
    PAIR at the FRONT of the FallbackEmulationLib run; image has them at the END. That +86 is B81 (mine).
So BdsDxe's 72% raw-ndiff is ONE -31 offset (PvUefiLib) rippling every displacement downstream, PLUS the
+86 pair. B81 can't byte-align the cluster until PvUefiLib's -31 is fixed; they must land together.
PAIR-ORDER caveat: clang emits PvUefiQueryFallbackEmulation AFTER its caller FallbackEmulationEnabled
(caller-adjacency), reversed vs the image (callee PvUefiQuery first). TESTED and FAILED to steer:
move-PvUefiQuery-only, move-both-to-end, move-both + declare PvUefiQuery in public FallbackEmulationLib.h
-- all three still emit FallbackEmulationEnabled then PvUefiQuery. So lane4's external=definition-order
model does NOT hold for this clang case; the image's clang emitted callee-before-caller (image
FallbackEmulationEnabled@0x1797f genuinely calls PvUefiQuery@0x1793d which precedes it), unreproducible
from source ordering alone. LESSON: delta(b-t) walk over funcorder-placed functions in image-addr order
pinpoints a layout cascade's single origin; raw ndiff % is displacement-cascade noise, useless as a
progress signal.

-31 ORIGIN PINNED + HANDED TO LANE4: the single missing PvUefiLib function is at image 0x9e74..0x9e91
(~30 bytes, between PvUefiSetMode and PvUefiIsConfidential; everything above it is d=0 byte-aligned).
Bytes: push %rcx; call PvUefiNegotiateFeatures(0x9b89); xor ecx,ecx; testb $0x4,global@0x2aeb2; movabs
$0x8000000000000003(EFI_UNSUPPORTED); cmovne(bit set->EFI_SUCCESS); pop %rcx; ret. A public PvUefiLib
negotiate-then-feature-check API, DCE'd/inlined in our build. BdsDxe links the DEFAULT PvUefiLib.inf.
lane1's earlier 0x94xx guesses (PvUefiWriteFeatures/ReadMagic/IsPresent/WriteMagic/GoneVirtual) are RED
HERRINGS -- all d=0 aligned. B81 (FallbackEmulation pair move + header decl) is STAGED on branch
b81-fallback-pair (SHA bc7716e3d7, off G206 8326398cb8), HELD -- can't byte-verify the cluster until
lane4's -31 fix lands; the ~80-byte pair sub-order residual is a separate small non-cascading item.
