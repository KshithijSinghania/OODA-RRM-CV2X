#!/usr/bin/env python3
"""Emergency handling v2 for the live ns-3 loop:  python patch_emergency.py   (run in the OODA folder, AFTER patch_live_obs.py)

New loop flag --ns3_emergency (needs --ns3_live_obs):
  1. Protect the cells that actually carry emergency traffic: every cell that SERVES the emergency vehicle or a vehicle inside its
     300 m alert zone (ns-3 serving cell) is decided every window, with its own served vehicles and no 3-vehicle minimum
     (live_observe.py, emergency override). Other cells are unchanged (nearest-site zones, minimum 3).
  2. Make the emergency decision reach the radio: after each window the bridge writes prio_KKKK.csv (before resp_KKKK.csv)
     listing the sites whose NEW decision is Emergency. ns-3 patched with patch_prio.py and run with --prioSched=1 then
     sends that cell's emergency traffic (the emergency vehicle and the alert-zone vehicles it serves) on a
     delay-critical priority bearer, re-checked every 100 ms.
  3. Emergency tags are fresh: a site that is not decided in a window loses its Emergency/Busy tag (so 'protect' and priority
     stop when the emergency has left), instead of keeping the last tag indefinitely.
Without --ns3_emergency nothing changes. Writes .bak_emerg copies first; refuses to run twice."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_emergency' in s: sys.exit(f'{path}: already patched')
    if 'ns3_live_obs' not in s and 'live_chains' not in s: sys.exit(f'{path}: run patch_live_obs.py first')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_emerg'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

patch('ooda_loop.py', [
("a = ap.parse_args()\n",
 "ap.add_argument('--ns3_emergency', action='store_true', help='emergency v2: decide every cell serving emergency traffic (no 3-vehicle minimum), write prio_KKKK.csv for the ns-3 priority bearer, fresh emergency tags')\n"
 "a = ap.parse_args()\n"
 "if a.ns3_emergency and not a.ns3_live_obs: sys.exit('--ns3_emergency needs --ns3_live_obs')\n"),
("every window, every zone with >= {_LO.min_n} regular vehicles;",
 "every window, every zone with >= {_LO.min_n} regular vehicles{' + every cell serving emergency traffic (any size)' if a.ns3_emergency else ''};"),
("min_vehicles=a.live_min_vehicles, net=a.live_net)",
 "min_vehicles=a.live_min_vehicles, net=a.live_net, emergency_cells=a.ns3_emergency)"),
])

patch('ns3_bridge.py', [
("        s.rule = _Rule(a.ns3_rule, getattr(a, 'ns3_persist', 2)) if getattr(a, 'ns3_rule', None) else None\n",
 "        s.rule = _Rule(a.ns3_rule, getattr(a, 'ns3_persist', 2)) if getattr(a, 'ns3_rule', None) else None\n"
 "        s.emergency = getattr(a, 'ns3_emergency', False)\n"),
("        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n        for site, t in s.ptag.pop(k, {}).items(): s.last_tag[site] = t\n",
 "        new_tags = s.ptag.get(k, {})\n"
 "        if s.emergency:                                    # fresh tags: a site not decided in window k loses its Emergency/Busy tag\n"
 "            for site in list(s.last_tag):\n"
 "                if site not in new_tags: s.last_tag.pop(site)\n"
 "            prio = sorted(site for site, t in new_tags.items() if t == 'emergency_preempt')\n"
 "            tmpp = os.path.join(s.D, f'prio_{k:04d}.tmp')\n"
 "            with open(tmpp, 'w') as f: f.write('site\\n' + ''.join(f'{x}\\n' for x in prio))\n"
 "            os.replace(tmpp, os.path.join(s.D, f'prio_{k:04d}.csv'))          # written BEFORE resp_k, which ns-3 waits for\n"
 "        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n        for site, t in s.ptag.pop(k, {}).items(): s.last_tag[site] = t\n"),
])
print('done: add --ns3_emergency to the loop command (with --ns3_live_obs); ns-3 needs patch_prio.py and --prioSched=1')
