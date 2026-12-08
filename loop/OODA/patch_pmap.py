#!/usr/bin/env python3
"""L7, power meaning:  python patch_pmap.py   (run in the OODA folder, AFTER patch_hold.py)

Decide's power_budget_dbm is a per-class MAXIMUM VEHICLE power (system model: max_vehicle_power_dbm 23). The bridge has
been turning those budgets into a base-station (gNB) downlink power offset, which the proposal never defines.
--ns3_power_map none : the budgets are NOT turned into gNB power (offset 0 from the policy). The cell's downlink power then
                       changes only through the parts of the policy that are gNB actions (interference-coordination
                       back-off of neighbours) and the enforcer's correction. Pre-emption, class split, everything else
                       unchanged.
--ns3_power_map budget (default) : the old mapping, so old command lines behave as before.
Writes .bak_pmap copies first; refuses to run twice."""
import shutil, sys
def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_power_map' in s or 'pmap' in s: sys.exit(f'{path}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_pmap'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)
patch('ooda_loop.py', [
("ap.add_argument('--ns3_hold',",
 "ap.add_argument('--ns3_power_map', default='budget', choices=['budget', 'none'], help='none: do not turn Decide vehicle power budgets into gNB downlink power (L7)')\n"
 "ap.add_argument('--ns3_hold',"),
])
patch('ns3_bridge.py', [
("        d = 10 * math.log10(max(pavg, 1e-9) / 10 ** (s.full / 10))\n",
 "        d = 10 * math.log10(max(pavg, 1e-9) / 10 ** (s.full / 10))\n"
 "        if getattr(s, 'pmap', 'budget') == 'none': d = 0.0                        # L7: vehicle power budgets are not gNB power\n"),
("        s.hold = getattr(a, 'ns3_hold', 1);",
 "        s.pmap = getattr(a, 'ns3_power_map', 'budget') or 'budget'\n        s.hold = getattr(a, 'ns3_hold', 1);"),
])
print('done: add --ns3_power_map none')
