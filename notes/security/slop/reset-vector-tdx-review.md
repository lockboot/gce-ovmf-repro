# Reset-vector / earliest-SEC review (TDX) — pre-CC-type access audit

Batch item (1). Closes finding #4 ([INFER]) of
[svsm-tdx-reachability.md](svsm-tdx-reachability.md): confirm, by address, that no
SEV MSR/CPUID/GHCB — nor any host-live channel — executes before the firmware
knows it is running as a TD.

## Evidence source

Raw VTF (reset-vector Volume Top File, GUID
`1BA0062E-C779-4582-8566-336AE8F78F09`), the last file in the image. Carved
`images/gce-ovmf-tdx-624ac419.fd` bytes `0x1ff600..0x200000` (maps to
`0xfffff600..0xffffffff`) and disassembled 32-bit
(`objdump -b binary -m i386:intel`). This is raw assembly, not a PE module, so it
is byte-compared as the VTF — **out of my module-reconstruction scope**; this is
an audit read only. Structure matches upstream OVMF `ResetVector`
(`IntelTdx.asm` `IsTdx`, `AmdSev.asm` `CheckSevFeatures`/`SevEsIdtVmmComm`,
`PageTables64.asm`); no GCE modification observed in the reset vector.

## The work-area guest-type byte

A single byte at `ds:0x80b000` holds the decided CC type (OVMF
`CONFIDENTIAL_COMPUTING_WORK_AREA.Header.GuestType`):
- `0` = non-encrypted (never written on these paths)
- `1` = AMD SEV — set at `0xfffffbd9` after `CheckSevFeatures` confirms SEV
- `2` = Intel TDX — set at `0xfffffa21` after `IsTdx` confirms TDX

Every later step branches on this already-decided byte (`cmp [0x80b000],2` at
`fffffa5c/fffffa74/fffffa89`; `cmp [0x80b000],1` at `fffffb1d/fffffb7d`).

## The TD entry path, instruction by instruction

1. `0xfffffff0` (CPU reset): `mov eax,cr0; test al,1; jz <real16>; jmp <PM>`.
   The TD is launched in **protected mode** (CR0.PE=1) by the TDX module, so the
   `jz` is NOT taken and control goes to the 32-bit PM entry (`0xffffff1d`).
   Legacy/SEV guests enter in real mode (PE=0) and take the `jz` to a disjoint
   16-bit path. **The TD and SEV paths diverge at the very first instruction, on
   a CPU/TDX-module-set bit, not a host-answered one.**
2. `0xffffff1d` → `0xfffffa53` → `0xfffffa33`: `cli`, `lgdt [0xfffffeb8]`,
   far-jmp `0x10:0xfffffa43`, load flat 32-bit segments (`0x18`). No CPUID/MSR.
3. `0xfffffa0b` → **`IsTdx` at `0xfffff9a2`** (`IntelTdx.asm`):
   - `CPUID.0` → require vendor `GenuineIntel` (`fffff9a7`)
   - `CPUID.1` → require ECX bit 31 (hypervisor-present) (`fffff9c6`)
   - `CPUID.0` → require max basic leaf ≥ `0x21` (`fffff9d5`)
   - `CPUID(0x21,0)` → require signature `IntelTDX␠␠␠␠` (`fffff9e6`)
   - all match → `eax=1`; result tested at `fffffa0d` (`je` if not TDX).
   On a TD, this sets GuestType=2 at `fffffa21` (BSP; AP path `esi!=0` spins on
   `0x80b004`).

**Instructions executed before GuestType is set on the TD path: one `lgdt` and
exactly four `CPUID`s (leaves 0, 1, 0, 0x21). No RDMSR/WRMSR. No GHCB. No
TDCALL/VMCALL. No port I/O (fw_cfg).** Verified absence by byte scan: no
`66 0f 01 cc` (TDCALL), no `0f 01 c1` (VMCALL), no `in/out` opcodes anywhere in
the VTF.

All four CPUID leaves (0, 1, 0x21) are served from the TD's **measured CPUID
configuration** (the same TDCS/TDINFO CPUID table SecMain's #VE handler reads at
`base+0x80e010`, documented in the SVSM audit §1). They are not per-instruction
host channels.

## Where the SEV CPUID/MSR actually is, and why a TD never reaches it

- `CheckSevFeatures` (`0xfffffbb1`, `AmdSev.asm`):
  `CPUID.0x80000000` → `cmp eax,0x8000001f; jl <notsev>` (`fffffbb8`);
  `CPUID.0x8000001F; bt eax,1; jae <notsev>` (`fffffbc4`);
  only then `RDMSR 0xC0010131` (SEV_STATUS, `fffffbd1`) and a second
  `RDMSR 0xC0010131` (`fffffbf0`) to extract the C-bit position.
- `SevEsIdtVmmComm` / GHCB MSR protocol (`0xfffffc41`, `0xfffffcc6`+):
  `WRMSR/RDMSR 0xC0010130` + `vmgexit` (`fffffc55/fffffd1c/fffffd54`), and the
  SNP sanity `RDMSR 0xC0010131` at `fffffce3`. This is the #VC handler body.

These are reached **only on the non-TDX dispatch**. The long-mode-transition
dispatcher (`cmp eax,1/2` at `fffff8f3`) routes to `CheckSevFeatures`
(`fffffb93`) only in its `else` arm (`fffff901`); for a TD the dispatch selector
is computed from GuestType (`fffffa5c`: TDX→`eax=1`) and always lands on the
page-table arm, never the SEV arm. Because `IsTdx` runs *first* (step 3, before
any dispatch), GuestType is already `2` by the time the dispatcher runs.

Even if `CheckSevFeatures` were entered on a TD, it would exit at the first gate:
`CPUID.0x8000001F` is served from the measured config with SEV bit 1 clear, so
`jae <notsev>` (`fffffbca`) is taken before the SEV_STATUS RDMSR — the live-host
MSR is never read. (Matches audit §1: the measured CPUID config gates the
host-controlled MSR.)

## TDX-specific MSR skip (incidental confirmation)

The EFER long-mode-enable block (`mov ecx,0xC0000080; rdmsr; bts eax,8; wrmsr`
at `fffff87a..fffff885`) is **skipped on the TD path**: `fffffa89` does
`cmp [0x80b000],2; ... jmp 0xfffff876`, and `fffff876: test eax,eax; jne
0xfffff8b2` jumps past the EFER RDMSR/WRMSR when GuestType=TDX (EFER is TDX-module
managed / not guest-writable). So even the one non-SEV MSR in the transition is
not executed by a TD.

## Verdict

Finding #4 upgraded **[INFER] → CONFIRMED**. On a TD, from the reset vector to
the hand-off into SecMain, the only pre-CC-type operations are a GDT load and
four measured-config CPUIDs. No MSR, GHCB, TDCALL/VMCALL, or fw_cfg access occurs
before `GuestType=TDX` is established. The SEV CPUID(0x8000001F)/SEV_STATUS and
all GHCB-MSR traffic live on dispatch arms taken only when GuestType != TDX, and
the #VC/GHCB handler is never invoked on a TD (no #VC vector). The TD-vs-SEV
decision itself rests on CPUID (leaf 0x21 for TDX, leaf 0x8000001F for SEV), both
from the TD's measured CPUID configuration — not a live host channel.

Net effect on the audit: there is **no pre-CC-type host-controlled input** in the
reset vector. This removes the last open gap in the SEV-reachability audit.
```
addresses cited (file offset = addr & 0xfffff, within the carved VTF):
  fffffff0 reset / CR0.PE branch     fffff9a2 IsTdx (CPUID 0/1/0/0x21)
  fffffa21 set GuestType=TDX(2)      fffffbb1 CheckSevFeatures (CPUID 0x8000001F)
  fffffbd1/fffffbf0 RDMSR SEV_STATUS fffffc41+ #VC/GHCB (WRMSR/RDMSR 0xC0010130)
  fffff87a EFER block (skipped @fffffa89 on TD)
```
