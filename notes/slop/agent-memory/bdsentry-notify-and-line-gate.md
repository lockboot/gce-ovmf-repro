---
name: bdsentry-notify-and-line-gate
description: "BdsEntry G24 rev5 unable-to-boot host-notify (done, byte-exact tail) and the residuals that gate full BdsEntry byte-identity."
metadata:
  type: project
  modified: 2026-12-23T14:13:51.241Z
---

BdsEntry +27 was a missing G24-family host-notify, reconstructed as **G24 rev 5** (lane4 commit
`bd33af2368`, branch lane4-repro). On the final unable-to-boot path, right after the
`[Bds] Unable to boot!` DEBUG and before PlatformBootManagerUnableToBoot/CpuDeadLoop, the image does:

    PvUefiLogBootInfo (0, 0);                       // host call CallCode 0xb, event 0
    Port = GceHostNotifyPort;                        // reuse the G24 rev4 global in BmBoot.c
    if ((Port != 0) && (IoRead32 (Port) != 0)) {     // same guard+liveness as BmNotifyHost*
      IoWrite32 (Port, 6); IoWrite32 (Port, 2); IoWrite32 (Port, 2);
    }

This tail is now **byte-identical** to the image (target 0x21cf0..0x21d50). BdsEntry own net
dropped +27 -> +5. Needed BdsDxe.inf to gain GooglePkg + IoLib + PvUefiLib (neither added lib has a
CONSTRUCTOR, so AutoGen dispatch is unchanged; PvUefiLib was already in the closure via
UefiBootManagerLib). Security: failure-path telemetry on the already-documented [[sev-cluster-liborder-wall]]-era
G1/G24 host-notify channel; does NOT change boot selection, so not a new security row.

Line alignment DONE (rev5 fixup, lane4 commit `64ac9de4ad`): all four BdsEntry.c ASSERT __LINE__
immediates now byte-match the image (assertlines reports no BdsEntry.c mismatch). The shift was NOT
a single top-of-file step -- it is TWO regions (use assertlines, not just the high asserts):
- Top: image has only +3 vs upstream (the 2 includes + the extern). rev5's 4-line explanatory
  comment + blank were REMOVED (charter: no explanatory comments in source; they belong in the
  commit msg/PATCHES). That snaps the low asserts (Index==0 image 276, ASSERT_EFI_ERROR(Status) 635).
- Mid: image has +46 between line 635 and BdsEntry's body; realized as a 46-line code-free
  placeholder block labelled "(placeholder, ours)" just before the BdsEntry function (content
  unknown, line count only). That snaps the high asserts (FirmwareVendor 761, Status 1115).
Watch out: editing BdsEntry.c with a Python text-mode read/write FLATTENS CRLF->LF (edk2 files are
CRLF) and makes git show the whole file changed; convert back (open rb, replace b'\n'->b'\r\n', wb)
or use the Edit tool (preserves CRLF). See [[byte-exact-levers]].

The former BdsEntry +5 is RESOLVED as **G24 rev 6** (lane4 commit `23ad0cb179`): it was a missing
`if (!PcdGetBool (PcdCsmBoot))` guard wrapping the platform-recovery / default-boot fallback in the
unable-to-boot region. When the host requests legacy/CSM boot (fw_cfg etc/csm-boot, PcdCsmBoot,
token 41), the firmware skips UEFI recovery/default and goes straight to host-notify +
PlatformBootManagerUnableToBoot + CpuDeadLoop (host-visible behaviour). Decode: the thunk at target
0x10c6 was DxePcdLib LibPcdGetBool (fetch PCD protocol, GetBool at vtable +0x30); the adjacent
`cmpb $0,[0x29565]` was PcdGetBool(PcdPlatformRecoverySupport)'s OWN module storage (NOT a GCE
global -- our build already emitted it; it only sat next to GceHostNotifyPort by data layout). The
`if (!BootSuccess)` test is compiler-elided (do/while exits only when false). Added PcdCsmBoot to
BdsDxe.inf [Pcd] (dynamic, 0 source lines). BdsEntry own net is now +0 (instruction-complete), all
four ASSERT __LINE__ byte-exact.

BdsDxe module byte-identity now gated ONLY on the PvUefiLib StreamOut closure (+473, lane2).
