# asmlift/qfw: transcriber for the InstallQemuFwCfgTables asm lift (G268)

How `edk2/OvmfPkg/AcpiPlatformDxe/QemuFwCfgAcpiAsm.c` was produced (lane3). Kept as the record of
the lift and as a starting point for unwrapping it back into C; it is NOT a general tool.

- `qfw_sym.py`: parses the QemuFwCfgAcpiPlatform map into image-VA symbols (`.text`, `.rodata`,
  `.data`, `.bss`).
- `qfw_mem.py`: memory-operand helpers.
- `qfw_tx.py`: transcribes the image's InstallQemuFwCfgTables (`out/<snap>/diff/QemuFwCfgAcpiPlatform.tgt.s`)
  into an asm body with symbolic call/data targets, the 2 jump tables and the 63 strings re-emitted;
  writes `work/asmlift/qfw_body.txt`.
- `build_sibling.py`: splices that body into a copy of `QemuFwCfgAcpi.c` (naked attribute, `#line 1`,
  the end-of-file helper reference table that puts the 8 static helpers after Install in the image's
  order).

Function-specific and hard-coded: the address window (`LO/HI`, `INSTALL_START`), string/table ranges,
the -2 `.text` shift after Install, the `.data/.bss` = map + 0x40 offset, Install's image size 0x2107,
and the source line numbers in `build_sibling.py`. Run from the repo root after `make asmdiff
MOD=QemuFwCfgAcpiPlatform` on a faithful-C build.
