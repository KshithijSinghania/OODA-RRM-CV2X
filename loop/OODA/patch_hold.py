import shutil, sys
def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_hold' in s or 'last_k' in s: sys.exit(f'{path}: already patched')
    if 'prb_on' not in s and 'ns3_prb' not in s: sys.exit(f'{path}: run patch_prb.py first')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_hold'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)
patch('ooda_loop.py', [
("ap.add_argument('--ns3_prb', action='store_true',",
 "ap.add_argument('--ns3_hold', type=int, default=1, help='windows a site keeps its last valid plan without a new valid decision, then back to default (default 1)')\n"
 "ap.add_argument('--ns3_prb', action='store_true',"),
])
patch('ns3_bridge.py', [
("        s.prb_on = getattr(a, 'ns3_prb', False); s.pprb, s.prb = {}, {}\n",
 "        s.prb_on = getattr(a, 'ns3_prb', False); s.pprb, s.prb = {}, {}\n"
 "        s.hold = getattr(a, 'ns3_hold', 1); s.hold = 1 if s.hold is None else s.hold; s.last_k = {}\n"),
("    def _respond(s, k):\n        cells, _ = s._wait(k)\n",
 "    def _respond(s, k):\n        cells, _ = s._wait(k)\n"
 "        for site in s.pending.get(k, {}): s.last_k[site] = k     # valid decision in window k\n"
 "        for site in list(s.last_k):                             # no valid decision for more than s.hold windows: back to default\n"
 "            if k - s.last_k[site] > s.hold:\n"
 "                s.last_k.pop(site); s.last_delta.pop(site, None); s.enf_res.pop(site, None)\n"
 "                s.prb.pop(site, None); s.uepow.pop(site, None); s.pprb.get(k, {}).pop(site, None); s.ppow.get(k, {}).pop(site, None)\n"),
])
print('done')
