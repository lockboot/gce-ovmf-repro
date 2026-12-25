#!/usr/bin/env python3
# ghnorm.py <pseudo-c-file> : normalise Ghidra decompiler noise so a pure register / spill-slot /
# scheduling difference collapses to IDENTICAL text, while a source/behaviour difference survives.
# Ghidra names SSA values and stack slots after registers/offsets (uVar3, local_28, ...), so two
# builds differing only in allocation get different auto-names in the SAME structural positions;
# renaming every auto-name by order of first appearance canonicalises that. Real callees (resolved
# symbols), real 64-bit constants (EFI_STATUS etc.) and control-flow survive.
import sys, re
text = open(sys.argv[1]).read()
AUTO = re.compile(
    r'\blocal_[0-9a-fA-Fx]+\b'
    r'|\b[a-z]{1,5}Stack_?[0-9a-fA-Fx]+\b'
    r'|\b[a-z]{1,5}Var[0-9]+\b'
    r'|\bu?Stack_[0-9a-fA-Fx]+\b'
    r'|\b(?:in|unaff|extraout|in_stack)_[A-Za-z0-9_]+\b'
    r'|\b(?:DAT|LAB|FUN|UNK|PTR|code|joined|switchD|caseD|switchdataD)_[0-9a-fA-F_]+\b'
    r'|\b[su]_[A-Za-z0-9_]*_[0-9a-fA-F]+\b'
    r'|\bparam_[0-9]+\b'
)
mapping = {}; n = [0]
def repl(m):
    k = m.group(0)
    if k not in mapping:
        n[0] += 1; mapping[k] = "N%d" % n[0]
    return mapping[k]
text = AUTO.sub(repl, text)
text = re.sub(r'\bFN_[0-9a-fA-F]+\b', 'ENTRYFN', text)      # the entry fn's created auto-name
text = re.sub(r'\b0x[0-9a-fA-F]{5,15}\b', 'ADDR', text)     # 5..15 hex = address; 16-digit const kept
text = re.sub(r'[ \t]+$', '', text, flags=re.M)             # trailing ws
sys.stdout.write(text)
