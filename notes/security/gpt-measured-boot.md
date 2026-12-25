# Finding: unhardened GPT parser in the measured-boot path (CVE-2024-13745 + GHSA-xvv8-66cq-prwr)

Scope: a guest/host -> firmware
path. `SecurityPkg/Library/DxeTpm2MeasureBootLib/DxeTpm2MeasureBootLib.c` `Tcg2MeasureGptTable`
(:130) parses an attacker-controlled boot-disk GPT inside the measured-boot path with no header
validation and no overflow-safe sizing. The upstream fix (extract the hardened parser into
`MdeModulePkg/Library/GptLib`) is **absent** (GptLib does not exist in the tree; the inline parser is
present). Two upstream issues map onto this one function; keep them distinct.

## The two upstream issues (advisory-pinned, web-cited)
- **CVE-2024-13745 - measure != use (measurement integrity).** DxeTpm2MeasureBootLib carried its own
  GPT parser separate from PartitionDxe, reading LBA 1 directly with a relaxed, CRC-less check, so
  the table measured into PCR[5] could diverge from the one PartitionDxe validates and the system
  actually uses. The fix extracted a shared GptLib so "the exact same partition table measured into
  PCR[5] is the one parsed and used." (Debian tracker: bookworm/trixie vulnerable, sid/forky fixed.)
- **GHSA-xvv8-66cq-prwr - integer overflow -> buffer overflow (memory safety).** A malicious GPT read
  from disk by Tcg2MeasureGptTable triggers an integer overflow that leads to a buffer overflow.
  (Its CVE id was not in the search; do not merge its number with 13745.)

## In-tree code: what is and isn't checked (VERIFIED, source)
`Tcg2MeasureGptTable` reads the primary header from LBA 1 of the untrusted disk
(`:191` DiskIo->ReadDisk at `1 * BlockSize`). The ONLY validation before use is
`PrimaryHeader->SizeOfPartitionEntry != 0` (`:207`). There is NO header-signature check
(EFI_PTAB_HEADER_ID), NO Header.CRC32 check, NO PartitionEntryArrayCRC32 check, NO MyLBA check, and NO
bound/overflow check on the two untrusted UINT32 fields `NumberOfPartitionEntries` /
`SizeOfPartitionEntry` (UefiGpt.h:66,73). Then:
- `:216` `EntryPtr = AllocatePool (NumberOfPartitionEntries * SizeOfPartitionEntry)` -- a **UINT32 *
  UINT32 multiply in 32-bit** (both operands unsigned int), so it **wraps mod 2^32**. `:226`
  ReadDisk uses the same wrapped length.
- `:240-246` the count loop iterates the FULL untrusted `NumberOfPartitionEntries` and dereferences
  `PartitionEntry->PartitionTypeGUID`, advancing by `SizeOfPartitionEntry` each time -- i.e. it walks
  `NumberOfPartitionEntries * SizeOfPartitionEntry` bytes regardless of the (possibly wrapped, tiny)
  `EntryPtr` allocation.
- `:251` `EventSize = (UINT32)(... + NumberOfPartition * SizeOfPartitionEntry)` -- `NumberOfPartition`
  is UINTN (`:141`), so this product is 64-bit but the whole expression is **truncated to UINT32**;
  `:253` allocates from the truncated size while `:280` writes each entry at the full-width offset
  `NumberOfPartition * SizeOfPartitionEntry`.

## Reachability (VERIFIED, source)
Called at `:701` from `DxeTpm2MeasureBootHandler` (the Security2 FileAuthentication handler) when the
loaded image's device path contains a Media HardDrive node: the handler locates the disk's
BlockIo/DiskIo handle and measures its GPT, once (`mTcg2MeasureGptTableFlag`/`mTcg2MeasureGptCount`
gate, `:152`,`:701`). So it fires when the FIRST boot image is loaded from a partition on the boot
disk, during BDS, before the OS. On TDX the CC protocol is present, so it measures `EV_EFI_GPT_EVENT`
with `PCRIndex = 5` (`:263`) -> MapPcrToMrIndex(5) = **RTMR1** (ties to the measurement map).
The boot disk's GPT is attacker-controlled (the host's virtual disk, or an in-guest attacker who
controls disk contents). So the untrusted header fields are attacker-supplied.

## Realistic outcome (classification - honest)
- **Firmware DoS (OOB read) - CERTAIN.** A crafted header with
  `NumberOfPartitionEntries * SizeOfPartitionEntry >= 2^32` wraps the `:216`/`:226` size to a tiny
  value; the count loop (`:240`) then dereferences far past the small allocation -> OOB read -> #PF
  -> firmware crash during the boot measurement -> the TD fails to boot. (Alternatively a huge but
  non-wrapping size makes AllocatePool return NULL, which IS handled at `:217`.)
- **Measure != use (CVE-2024-13745) - PRESENT.** Because the parse is CRC-/signature-less and
  independent of PartitionDxe, the GPT measured into RTMR1 need not equal the partition table the
  system validates/uses. A verifier cannot treat the RTMR1 EV_EFI_GPT_EVENT as a faithful record of
  the used partition table.
- **Controlled heap OOB write (code-exec) - NOT cleanly reachable, as analysed.** The `:251` UINT32
  truncation needs `NumberOfPartition * SizeOfPartitionEntry > 2^32`, but `NumberOfPartition <=
  NumberOfPartitionEntries` and the `:216` 32-bit allocation uses `NumberOfPartitionEntries *
  SizeOfPartitionEntry`; for EventSize to truncate, that product must exceed 2^32, which means the
  `:216` allocation ALSO wrapped to a tiny buffer and the count loop OOB-reads/#PFs before counting
  enough partitions to reach the truncated-write path. So the two defects are gated by the same
  product and the reachable manifestation is the over-read DoS, not a controlled contiguous overflow.
  If a disk/heap arrangement can be demonstrated that reaches the `:280` write with a truncated
  `EventSize` (none was found), this escalates to firmware memory corruption (Critical).

## Relation to the measured-boot review
The measured-boot review (see SECURITY.md) established measure==execute for the boot IMAGE (single read, no TOCTOU). This is the
complementary exception for the GPT: the GPT measurement uses a SEPARATE, CRC-less, memory-unsafe
parse, so for the GPT specifically measure can diverge from use (CVE-2024-13745) and the parser can
be crashed by the attacker (over-read DoS). It does not give an append/forge primitive on RTMR1
beyond what that review already covers (append-only); it is a parser-robustness + measure-fidelity gap.

## Proposed rating
**Review**, not Critical, as it stands:
- The certain outcome is a boot-time DoS, which in the TDX/CC threat model is low (the host can deny
  service anyway).
- The measure!=use divergence is a real attestation-fidelity gap but the whole boot disk is already
  attacker/host-controlled and outside MRTD, so it adds little the verifier didn't already have to
  distrust.
- Escalates to **Critical** only if the `:280` OOB write is shown reachable (firmware heap corruption
  in the measured-boot TCB with attacker-controlled bytes).
Either way it is a genuine, source-confirmed instance of an unfixed post-202302 upstream security
item (CVE-2024-13745 / GHSA-xvv8-66cq-prwr) on a reachable guest->firmware path, worth a SECURITY.md
row.

## Stress-test verdict (:280 OOB-write reachability) - READ-FAULTS-FIRST, write NOT reachable

Settled by control-flow ordering, source-level:
1. **The count loop (:240-246) runs to completion before any second allocation or write.** It is a
   pure READ walk: each iteration dereferences `PartitionEntry->PartitionTypeGUID` (:241) and
   advances `PartitionEntry += SizeOfPartitionEntry` (:245) across the full
   `NumberOfPartitionEntries` iterations. No write occurs in this loop. Only AFTER it finishes does
   the code compute `EventSize` (:251), `AllocateZeroPool` (:253), and run the copy/write loop (:277).
2. **The write at :280 can only under-allocate (truncate) if `NumberOfPartition * SizeOfPartitionEntry
   > 2^32`.** Because `NumberOfPartition <= NumberOfPartitionEntries`, that requires
   `NumberOfPartitionEntries * SizeOfPartitionEntry > 2^32`, i.e. the count-loop walk extent is > 4 GB.
   A > 4 GB contiguous READ walk from `EntryPtr` cannot complete: it crosses an unmapped / non-present
   page (and in a TD, unaccepted memory faults on access) and #PFs in the count loop (:241) - BEFORE
   `EventSize`/`AllocateZeroPool`/the write are ever reached. So on every input that would truncate
   `EventSize`, the read faults first.
3. **The wrap-to-small case is also read-fault-first.** If the :216 product wraps to a tiny buffer,
   `ReadDisk` (:226, same wrapped length) fills only that tiny buffer, but the count loop still walks
   `NumberOfPartitionEntries * SizeOfPartitionEntry` (>= 2^32 logical) -> over-read -> #PF in the count
   loop. The huge-but-non-wrapping case makes `AllocatePool` (:216) return NULL, handled at :217.
4. **No attacker-controlled write precedes the fault.** Between :216 and the copy loop the only writes
   are `ReadDisk` into `EntryPtr` (bounded by the wrapped length, in-bounds of its own allocation) and
   the fixed-size header `CopyMem` into `GptData` (:270, `sizeof(EFI_PARTITION_TABLE_HEADER)`, within
   the const part of `EventSize`). Neither is OOB.

Concrete illustration:
- `(NumberOfPartitionEntries, SizeOfPartitionEntry) = (0x10000, 0x10000)`: :216 product = 0x1_0000_0000
  -> UINT32 wraps to 0 -> AllocatePool(0) (tiny/NULL); the count loop then reads at
  `EntryPtr + Index*0x10000` and #PFs within the first handful of iterations (a few * 64 KB past a
  ~0-size block hits an unmapped/unaccepted page). Read fault; no write.
- `(2, 0x8000_0000)`: :216 product = 0x1_0000_0000 -> wraps to 0; count loop reads at
  `EntryPtr + 0x8000_0000` on iteration 1 -> #PF. Read fault; no write.
- `(1, 0x8000_0000)`: :216 product = 0x8000_0000 (no wrap) -> AllocatePool(2 GB) -> NULL -> handled.

**Verdict: the :280 OOB write is NOT reachable; the reachable manifestation is the count-loop
over-read -> #PF -> boot DoS. Review stands** (DoS low in the CC model; measure!=use divergence on an
already-untrusted, outside-MRTD disk). It would flip to Critical only if a mapped > 4 GB contiguous
readable+accepted region existed after `EntryPtr` for the count loop to traverse without faulting,
which the firmware's DXE memory map does not provide (heap is bounded to tens of MB, and TD memory is
not all accepted/present). This is an ordering proof over the source, not an executed test.

## Verified vs observed/spec
- VERIFIED (source, this tree): the missing CRC/signature/bound checks; the UINT32*UINT32 32-bit
  multiply at :216/:226; the UINTN->UINT32 EventSize truncation at :251 vs full-width copy at :280;
  the count loop at :240; reachability via :701 on a Media HardDrive device path; PCR5->RTMR1; GptLib
  absent / inline parser present.
- OBSERVED (advisory, web-cited): the CVE-2024-13745 "measure != use / CRC-less divergence" framing
  and the GHSA-xvv8-66cq-prwr "integer overflow -> buffer overflow" framing; the upstream fix =
  GptLib extraction.
- [my analysis]: the OOB-write-not-cleanly-reachable argument (shared-product gating) - reasoning,
  not a proof; could be stress-tested further.

Sources: tianocore/edk2 GptLib extraction (mail-archive edk2-commits msg15229; microsoft/mu_basecore
PR #1924 cherry-pick); tianocore/edk2 advisory GHSA-xvv8-66cq-prwr (Tcg2MeasureGptTable integer->
buffer overflow); Debian edk2 security tracker (CVE-2024-13745 status).

## Update (G186): the GCE image HAS the EventSize alloc-overflow guard

Reconstruction reading from the target image (gce-ovmf-tdx-624ac419), decoded from
SecurityStubDxe's Tcg2MeasureGptTable at image offset 0x13c3c: the GCE firmware DOES carry an
integer-overflow guard on the event-buffer allocation that our source was missing. Right before the
event AllocateZeroPool the image computes the product once (imulq), EventSize = (UINT32)(0x64 +
product), TotalSize = EventSize + 0x12, and does `cmpq product,TotalSize; jbe -> EFI_OUT_OF_RESOURCES`
(unsigned 64-bit). Source form: `TotalSize = EventSize + (sizeof(EFI_TCG2_EVENT)-sizeof(Event)); if
(TotalSize <= NumberOfPartition * SizeOfPartitionEntry) { Status = EFI_OUT_OF_RESOURCES; goto Exit; }`.

So the UINTN->UINT32 EventSize truncation path flagged above (the Critical-escalation worry) is in
fact guarded in the shipped GCE firmware: if the product wraps EventSize small, TotalSize <= product
and the parse bails with OUT_OF_RESOURCES before the under-allocation/copy. This is a CVE-class
(CVE-2024-13745 / GHSA-xvv8-66cq-prwr) overflow check present in the image. Our reconstruction was
missing it; G186 restores it (reproduces the imul/leal/leaq/cmpq/jbe sequence byte-for-byte; frame
0x68). Note this guards only the EVENT allocation; the `:216` EntryPtr multiply guard
(__builtin_umul_overflow) was already present in our source.
