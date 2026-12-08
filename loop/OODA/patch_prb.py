#!/usr/bin/env python3
"""Per-class resource split from the OODA policy:  python patch_prb.py   (run in the OODA folder, AFTER patch_policy.py and
patch_uepow.py)

New loop flag --ns3_prb (needs --ns3_policy): after each window the bridge writes prb_KKKK.csv
('site,urllc_pct,embb_pct,mmtc_pct,first', before resp_KKKK.csv) with, for every site that has a valid policy, that policy's
prb_priority shares and which of urllc/embb comes first in its priority_order. ns-3 run with --prbSplit=1 splits each
listed cell's downlink between URLLC and eMBB by these shares (see patch_split.py). A site whose chain fails keeps its last
valid value; a site never decided is not split. Writes .bak_prb copies first; refuses to run twice."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_prb' in s or 'prb_on' in s: sys.exit(f'{path}: already patched')
    if 'uepow_on' not in s and 'ns3_uepow' not in s: sys.exit(f'{path}: run patch_policy.py and patch_uepow.py first')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_prb'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

patch('ooda_loop.py', [
("ap.add_argument('--ns3_uepow', action='store_true',",
 "ap.add_argument('--ns3_prb', action='store_true', help='with --ns3_policy: per-class downlink resource split per site = the policy prb_priority (prb_KKKK.csv; ns-3 --prbSplit=1)')\n"
 "ap.add_argument('--ns3_uepow', action='store_true',"),
("if a.ns3_uepow and not a.ns3_policy: sys.exit('--ns3_uepow needs --ns3_policy')\n",
 "if a.ns3_uepow and not a.ns3_policy: sys.exit('--ns3_uepow needs --ns3_policy')\n"
 "if a.ns3_prb and not a.ns3_policy: sys.exit('--ns3_prb needs --ns3_policy')\n"),
])

patch('ns3_bridge.py', [
("        s.uepow_on = getattr(a, 'ns3_uepow', False); s.ppow, s.uepow = {}, {}\n",
 "        s.uepow_on = getattr(a, 'ns3_uepow', False); s.ppow, s.uepow = {}, {}\n"
 "        s.prb_on = getattr(a, 'ns3_prb', False); s.pprb, s.prb = {}, {}\n"),
("            if s.uepow_on:                                 # vehicle power = the policy's URLLC budget, last valid value per site\n",
 "            if s.prb_on:                                   # per-class resource split = the policy's prb_priority, last valid value per site\n"
 "                s.prb.update(s.pprb.pop(k, {}))\n"
 "                tmpr = os.path.join(s.D, f'prb_{k:04d}.tmp')\n"
 "                with open(tmpr, 'w') as f: f.write('site,urllc_pct,embb_pct,mmtc_pct,first\\n' + ''.join(f'{x},{u},{e},{m},{fi}\\n' for x, (u, e, m, fi) in sorted(s.prb.items())))\n"
 "                os.replace(tmpr, os.path.join(s.D, f'prb_{k:04d}.csv'))\n"
 "            if s.uepow_on:                                 # vehicle power = the policy's URLLC budget, last valid value per site\n"),
("        s.ppow.setdefault(s.cur_k, {})[s.site] = float(",
 "        _o = [c for c in (x.get('priority_order') or []) if c in ('urllc', 'embb')]\n"
 "        s.pprb.setdefault(s.cur_k, {})[s.site] = (int(x['urllc_pct']), int(x['embb_pct']), int(x['mmtc_pct']), _o[0] if _o else 'urllc')\n"
 "        s.ppow.setdefault(s.cur_k, {})[s.site] = float("),
])
print('done: add --ns3_prb to a --ns3_policy loop; ns-3 with --prioSched=1 --multiClass=1 --prbSplit=1')
