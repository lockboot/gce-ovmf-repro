---
name: crlf-edk2-files-edit-safely
description: Many GCE/OVMF edk2 source files are CRLF; editing them with a Python text-mode read+write silently converts the whole file to LF (a whole-file diff that breaks __LINE__/byte work). Use the Edit tool or preserve CRLF.
metadata:
  type: feedback
  modified: 2026-12-23T15:05:30.999Z
---

In the GCE edk2 reconstruction, many files are CRLF, not just the OvmfPkg/UefiCpuPkg DSCs the charter
names: e.g. MdeModulePkg/Core/Pei/Image/Image.c and PeiMain.inf are CRLF (`file` says "with CRLF
line terminators"; `grep -c $'\r'` equals the line count).

**Trap:** a Python edit that does `open(f).read()` ... `open(f,"w").write(s)` runs in text mode, so
the read translates CRLF->LF (universal newlines) and the write emits LF on Linux -> the ENTIRE file
flips to LF. git then shows a whole-file rewrite (1010/1010 lines changed), and the integrator rejects
whole-file diffs. lane5 hit this earlier; I hit it on Image.c this session.

**Why:** harmless at compile time (clang ignores \r), and __LINE__ is line-based so asserts still
match, but it destroys the byte-clean diff and looks like a whole-file rewrite.

**How to apply:**
- Prefer the Edit tool for CRLF files -- it preserves the file's line endings.
- If you must script an edit, open in binary (`open(f,'rb')`/`'wb'`) and operate on bytes, or
  `open(f, newline="")` so Python does not translate newlines.
- After any scripted edit to an edk2 file, check `git diff --stat` -- a huge insert+delete count
  (every line) means you flipped the endings. Fix with `sed -i 's/$/\r/'` on a pure-LF file to
  restore CRLF, then re-check the diff is small and `grep -c $'\r'` matches the line count.

See [[ascii-only-commit-messages]], [[compare-against-main-baseline]].
