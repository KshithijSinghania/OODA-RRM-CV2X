#!/usr/bin/env python3
"""Vehicle transmit power from the OODA policy:  python patch_uepow.py   (run in the OODA folder, AFTER patch_policy.py)

New loop flag --ns3_uepow (needs --ns3_policy): after each window the bridge writes uepow_KKKK.csv ('site,dbm', before
resp_KKKK.csv) with, for every site that has a valid policy, that policy's URLLC power budget (power_budget_dbm.urllc =
Decide's 'per-class maximum vehicle power'). ns-3 run with --uePowCtrl=1 sets every vehicle's transmit power to the value of
its serving site. A vehicle has one transmitter, so the URLLC budget is used: URLLC is the highest-priority class every
vehicle carries. A site whose chain fails keeps its last valid value. Writes .bak_uepow copies first; refuses to run twice."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_uepow' in s or 'uepow_on' in s: sys.exit(f'{path}: already patched')
    if 'policy_mode' not in s and 'ns3_policy' not in s: sys.exit(f'{path}: run patch_policy.py first')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_uepow'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

patch('ooda_loop.py', [
("ap.add_argument('--ns3_policy', action='store_true',",
 "ap.add_argument('--ns3_uepow', action='store_true', help='with --ns3_policy: vehicle transmit power per site = the policy URLLC power budget (uepow_KKKK.csv; ns-3 --uePowCtrl=1)')\n"
 "ap.add_argument('--ns3_policy', action='store_true',"),
("if a.ns3_policy:\n",
 "if a.ns3_uepow and not a.ns3_policy: sys.exit('--ns3_uepow needs --ns3_policy')\n"
 "if a.ns3_policy:\n"),
])

patch('ns3_bridge.py', [
("        s.ppol, s.attempt, s.act_pol, s.backoff = {}, {}, {}, {}\n",
 "        s.ppol, s.attempt, s.act_pol, s.backoff = {}, {}, {}, {}\n"
 "        s.uepow_on = getattr(a, 'ns3_uepow', False); s.ppow, s.uepow = {}, {}\n"),
("            s.plog.write(f\"{k},{' '.join(map(str, prio))},{' '.join(f'{o}:{v:.2f}' for o, v in sorted(s.backoff.items()))}\\n\"); s.plog.flush()\n",
 "            s.plog.write(f\"{k},{' '.join(map(str, prio))},{' '.join(f'{o}:{v:.2f}' for o, v in sorted(s.backoff.items()))}\\n\"); s.plog.flush()\n"
 "            if s.uepow_on:                                 # vehicle power = the policy's URLLC budget, last valid value per site\n"
 "                s.uepow.update(s.ppow.pop(k, {}))\n"
 "                tmpu = os.path.join(s.D, f'uepow_{k:04d}.tmp')\n"
 "                with open(tmpu, 'w') as f: f.write('site,dbm\\n' + ''.join(f'{x},{v:.2f}\\n' for x, v in sorted(s.uepow.items())))\n"
 "                os.replace(tmpu, os.path.join(s.D, f'uepow_{k:04d}.csv'))\n"),
("        s.ppol.setdefault(s.cur_k, {})[s.site] = (",
 "        s.ppow.setdefault(s.cur_k, {})[s.site] = float((pol.get('power_budget_dbm') or {}).get('urllc', 23))\n"
 "        s.ppol.setdefault(s.cur_k, {})[s.site] = ("),
])
print('done: add --ns3_uepow to a --ns3_policy loop; ns-3 with --uePowCtrl=1 (and --multiClass=1 for uplink traffic)')
