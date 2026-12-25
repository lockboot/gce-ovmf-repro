---
name: invented-global-is-really-a-pcd
description: "a reconstruction .data global that won't byte-match may be a FixedAtBuild PCD const the image reads; plus lib-vs-module AutoGen __LINE__ rule"
metadata:
  type: project
  modified: 2026-12-24T20:24:40.386Z
---

G171 (UiApp last 14 bytes, also touched BdsDxe). The 14 bytes were a prior
lane's INVENTED global `UINT16 GceHostNotifyPort = 0x504;` (.data) plus the
rip-displacement bytes of the code reading it. The image has no such global:
it reads the FixedAtBuild constant `PcdDebugAssertIoPort` (0x504, the port GCE's
DebugLib asserts on) directly at every site.

How to tell a global should be a PCD const:
- The value equals a known PCD default (0x504 = PcdDebugAssertIoPort, OvmfPkg.dec).
- The image loads it from a read-only address (< .data start) that in your build
  is that PCD's _gPcd_FixedAtBuild_* slot; all N reads hit the one address.
- The link flags have NO --icf (grep tools_def DLINK_FLAGS), so two identical
  consts are NOT folded -- the image reading the PCD slot means it reads the PCD
  symbol itself, not a merged copy.

Fix shape:
- Plain `CONST UINT16 x = 0x504;` in the using TU => clang -Oz INLINES the reads
  (immediates) and DCEs the global -> massive regression. `volatile const` keeps
  the load but is UNMERGEABLE -> lands at its own addr (wrong). Neither works.
- Library source: use `PcdGet16 (PcdDebugAssertIoPort)` + add the PCD (and
  OvmfPkg/OvmfPkg.dec) to the LIBRARY .inf [Pcd]. Lands in the LIBRARY AutoGen.
- Module source (BdsEntry.c): do NOT add the PCD to the module .inf -- that puts
  it in the MODULE AutoGen.c and shifts the DEBUG __LINE__ immediates
  (`movl $0xNNN,%edx`) inside ProcessLibraryConstructorList (verified: module PCD
  -> PLCL 0.963 non-exact; no-module-PCD baseline matches target). Instead declare
  `extern CONST UINT16 _gPcd_FixedAtBuild_PcdDebugAssertIoPort;` and read it; the
  linked DebugLib already defines that symbol. Line-neutral (1-for-1 line swaps).

KEY RULE: a library's [Pcd] lands in the LIBRARY's AutoGen (safe for the module's
ProcessLibraryConstructorList); a module's own [Pcd] lands in the MODULE AutoGen.c
and shifts every __LINE__ below it. PLCL byte-exactness is a direct read of module
AutoGen line count. [[ctor-order-wall-vs-autogen-shift]] [[byte-exact-levers]]
(AutoGen +N PCD shift). Anchor PLCL diffs on body[0:8] exact match -- fnmatch's
naive window latches onto a neighbouring function and understates the ratio
(same trap as [[reg-permutation-is-field-choice]]).
