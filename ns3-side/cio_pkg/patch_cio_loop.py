#!/usr/bin/env python3
r"""Loop side of the handover offsets (CIO). Run in the OODA folder (next to ooda_loop.py and ns3_bridge.py):
    python patch_cio_loop.py
Adds --ns3_cio to ooda_loop.py. With it, every window the bridge reads ns-3's req_KKKK_load.csv and writes cio_KKKK.csv
(before resp_KKKK.csv) for ns-3 --cioCtrl=1. The offset decision (fixed 2026-12-03, before any offset run):
  per site, from the measured window: mean eMBB DL queue per demand slot q (bytes)
    q > Q_HI = 8192  -> offset -3 dB (down to MIN = -9 dB: vehicles within ~6 dB of a neighbour may leave)
    q < Q_LO = 2048 for CALM = 2 windows in a row -> offset +3 dB (back towards 0)
  OODA gate: a site whose current Orient tag is 'emergency_preempt' keeps its offset (no handovers forced during an emergency).
  Q_HI / Q_LO are labelled post-hoc: placed between the working (1-2 KB) and collapsed (50-90 KB) site-0 queues seen in D50 a1u runs.
Log: DIR/cio_log.csv. Writes .bak_cio copies first; refuses to run twice."""
import shutil, sys
def patch(p, reps):
    s = open(p, encoding='utf-8').read()
    if 'patch_cio_loop' in s: sys.exit(f'{p}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{p}: anchor not found exactly once ({s.count(old)}):\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(p, p + '.bak_cio'); open(p, 'w', encoding='utf-8').write(s); print('patched', p)

patch('ooda_loop.py', [
    ("ap.add_argument('--ns3_emergency',",
     "ap.add_argument('--ns3_cio', action='store_true', help='handover cell offsets per site from measured load (cio_KKKK.csv; ns-3 --cioCtrl=1; patch_cio_loop.py)')\n"
     "ap.add_argument('--ns3_emergency',"),
])

CIO = r'''
class _Cio:
    """Handover cell offsets per site from the measured load (patch_cio_loop.py). Values fixed 2026-12-03."""
    Q_HI, Q_LO, STEP, MIN, CALM = 8192.0, 2048.0, 3.0, -9.0, 2
    def __init__(s, D):
        s.off, s.calm = {}, {}
        s.log = open(os.path.join(D, 'cio_log.csv'), 'a'); s.log.write('k,site,vehicles,embb_q_bytes,urllc_hol_ms_max,tag,cio_db\n'); s.log.flush()
    def update(s, k, load, tags):
        for site in sorted(load):
            r = load[site]; q = float(r['embb_q_bytes']); o = s.off.get(site, 0.0); t = tags.get(site)
            if t == 'emergency_preempt': pass                                  # OODA gate: keep the offset during an emergency
            elif q > s.Q_HI: o = max(s.MIN, o - s.STEP); s.calm[site] = 0
            elif q < s.Q_LO:
                s.calm[site] = s.calm.get(site, 0) + 1
                if s.calm[site] >= s.CALM and o < 0: o = min(0.0, o + s.STEP); s.calm[site] = 0
            else: s.calm[site] = 0
            s.off[site] = o
            s.log.write(f"{k},{site},{r.get('vehicles', '')},{q:.1f},{r.get('urllc_hol_ms_max', '')},{t or ''},{o:.1f}\n")
        s.log.flush()
'''

patch('ns3_bridge.py', [
    ('class NS3Loop:\n', CIO + '\nclass NS3Loop:\n'),
    ("        s.rule_mode = getattr(a, 'ns3_rule_mode', 'protect'); s.applied = {}; s.last_tag = {}; s.ptag = {}\n",
     "        s.rule_mode = getattr(a, 'ns3_rule_mode', 'protect'); s.applied = {}; s.last_tag = {}; s.ptag = {}\n"
     "        s.cio = _Cio(s.D) if getattr(a, 'ns3_cio', False) else None          # patch_cio_loop.py\n"),
    ("        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n",
     "        if s.cio:                                          # patch_cio_loop.py: handover offsets for the next window, BEFORE resp_k\n"
     "            lp = os.path.join(s.D, f'req_{k:04d}_load.csv')\n"
     "            if os.path.exists(lp):\n"
     "                load = {int(r['site']): r for r in csv.DictReader(open(lp))}\n"
     "                tags = dict(s.last_tag); tags.update(s.ptag.get(k, {}))\n"
     "                s.cio.update(k, load, tags)\n"
     "                tmpc = os.path.join(s.D, f'cio_{k:04d}.tmp')\n"
     "                with open(tmpc, 'w') as f: f.write('site,cio_db\\n' + ''.join(f'{x},{v:.1f}\\n' for x, v in sorted(s.cio.off.items())))\n"
     "                os.replace(tmpc, os.path.join(s.D, f'cio_{k:04d}.csv'))\n"
     "        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n"),
])
print('done')
