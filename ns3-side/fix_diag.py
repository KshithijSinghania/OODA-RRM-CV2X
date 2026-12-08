#!/usr/bin/env python3
"""Fix for patch_diag.py on ns-3.48: adapt DiagRx / DiagEmbbTx to the installed trace signatures."""
import os, re, shutil, sys
scen = 'scratch/indore-nr-12cell.cc'
s = open(scen).read()
if 'g_diag' not in s: sys.exit('apply patch_diag.py first')
if 'fix_diag' in s: sys.exit('already fixed')
M = 'src/applications/model/'

def decl(member, files):
    for h in files:
        h = M + h
        if not os.path.exists(h):
            continue
        for line in open(h):
            if re.search(r'TracedCallback<.*>\s+' + member + r'\s*;', line):
                return h, line.strip()
    return None, None

rh, rl = decl('m_rxTrace', ['udp-server.h', 'sink-application.h'])
th, tl = decl('m_txTrace', ['udp-client.h', 'source-application.h'])
print('Rx trace:', rh, '|', rl)
print('Tx trace:', th, '|', tl)
if not rl or not tl: sys.exit('trace declarations not found - send me the output above')
rx_addr = 'Address' in rl
tx_addr = 'Address' in tl

cc = open(M + 'udp-server.cc').read()
i_tr, i_rm = cc.find('m_rxTrace('), cc.find('RemoveHeader(seqTs')
print('udp-server.cc: m_rxTrace at', i_tr, ', RemoveHeader(seqTs at', i_rm)
if i_tr < 0 or i_rm < 0 or i_tr > i_rm:
    print(cc[max(0, min(x for x in (i_tr, i_rm) if x >= 0) - 600):][:1500])
    sys.exit('cannot confirm the Rx trace sees the SeqTs header - send me this output')

reps = []
if rx_addr:
    reps.append(('DiagRx(uint32_t ue, int cls, Ptr<const Packet> p)\n',
                 'DiagRx(uint32_t ue, int cls, Ptr<const Packet> p, const Address&) // fix_diag: ns-3.48 Rx carries the address\n'))
if tx_addr:
    reps.append(('DiagEmbbTx(uint32_t ue, Ptr<const Packet> p)\n',
                 'DiagEmbbTx(uint32_t ue, Ptr<const Packet> p, const Address&) // fix_diag: ns-3.48 Tx carries the address\n'))
if not reps: sys.exit('signatures already match - send me the output above')
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once: {old}')
    s = s.replace(old, new)
s = s.replace('/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py) */',
              '/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, fix_diag.py) */', 1)
shutil.copy(scen, scen + '.bak_fixdiag'); open(scen, 'w').write(s)
print('fixed', scen, '(Rx with address:', rx_addr, ', Tx with address:', tx_addr, ') - now: ./ns3 build')
