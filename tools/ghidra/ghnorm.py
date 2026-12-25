#!/usr/bin/env python3
# ghnorm.py <pseudo-c-file> : normalise Ghidra decompiler noise so a pure register / spill-slot /
# scheduling difference collapses to IDENTICAL text, while a source/behaviour difference survives.
# Renames every auto-generated identifier (uVarN, local_NN, LAB_/FUN_/DAT_...) by order of first
# appearance; strips analysis-warning comments; masks addresses; keeps real callees + 64-bit consts.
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
text = re.sub(r'\bFN_[0-9a-fA-F]+\b', 'ENTRYFN', text)
text = re.sub(r'^\s*/\* WARNING:.*?\*/\s*$', '', text, flags=re.M)   # analysis warnings = noise
text = re.sub(r'\b0x[0-9a-fA-F]{5,15}\b', 'ADDR', text)              # 5..15 hex = address; 16 kept
text = re.sub(r'[ \t]+$', '', text, flags=re.M)
text = re.sub(r'\n{3,}', '\n\n', text)                              # collapse blank runs left by strips
sys.stdout.write(text)
