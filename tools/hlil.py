#!/usr/bin/env python3
"""Navigate a Binary Ninja HLIL text export.

usage:
  hlil.py <file.txt> funcs                 list functions (addr, name, lines)
  hlil.py <file.txt> at <line>             name the function containing a line
  hlil.py <file.txt> body <name|addr>      print one function body
  hlil.py <file.txt> callers <name|addr>   functions that call the target
  hlil.py <file.txt> calls <name|addr>     functions the target calls
"""
import re, sys

HDR = re.compile(r'^([0-9a-f]{8})    (?P<decl>[A-Za-z].*\bsub_(?P<fn>[0-9a-f]+)\()')

def parse(path):
    lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
    funcs = []  # (addr, name, start_idx)
    for i, ln in enumerate(lines):
        m = HDR.match(ln)
        if m and int(m.group('fn'), 16) == int(m.group(1), 16):
            funcs.append((m.group(1), 'sub_'+m.group('fn'), i))
    # bounds
    out = []
    for k,(a,n,s) in enumerate(funcs):
        e = funcs[k+1][2] if k+1 < len(funcs) else len(lines)
        out.append((a,n,s,e))
    return lines, out

def resolve(funcs, key):
    key = key.replace('sub_','')
    for a,n,s,e in funcs:
        if n=='sub_'+key or a==key or a.endswith(key):
            return (a,n,s,e)
    return None

def main():
    path, cmd = sys.argv[1], sys.argv[2]
    lines, funcs = parse(path)
    if cmd=='funcs':
        for a,n,s,e in funcs: print(f'{a} {n} lines {s+1}-{e} ({e-s})')
    elif cmd=='at':
        L=int(sys.argv[3])-1
        cur=[f for f in funcs if f[2]<=L]
        print('in', cur[-1][:2] if cur else '?')
    elif cmd=='body':
        f=resolve(funcs,sys.argv[3]); 
        if not f: sys.exit('not found')
        print('\n'.join(lines[f[2]:f[3]]))
    elif cmd in ('callers','calls'):
        tgt=resolve(funcs,sys.argv[3])
        if not tgt: sys.exit('not found')
        if cmd=='callers':
            name=tgt[1]
            for a,n,s,e in funcs:
                body='\n'.join(lines[s:e])
                if re.search(r'\b'+name+r'\(', body): print(f'{a} {n} lines {s+1}-{e}')
        else:
            body='\n'.join(lines[tgt[2]:tgt[3]])
            for c in sorted(set(re.findall(r'\bsub_[0-9a-f]+', body))):
                if c!=tgt[1]: print(c)

if __name__=='__main__': main()
