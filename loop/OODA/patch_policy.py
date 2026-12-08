#!/usr/bin/env python3
"""'Real model' mode: python patch_policy.py (in the OODA folder, after patch_live_obs.py and patch_emergency.py).
--ns3_policy: the OODA policy is applied (power from its budgets, pre-emption -> priority flow, interference coordination ->
neighbour back-off within 600 m, emergency sites exempt), no RSRP rule; the enforcer only adds its correction."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_policy' in s or 'policy_mode' in s: sys.exit(f'{path}: already patched')
    if 'ns3_emergency' not in s: sys.exit(f'{path}: run patch_live_obs.py and patch_emergency.py first')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_policy'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

patch('ooda_loop.py', [
("if a.ns3_emergency and not a.ns3_live_obs: sys.exit('--ns3_emergency needs --ns3_live_obs')\n",
 "if a.ns3_policy:\n"
 "    if getattr(a, 'ns3_rule', None): sys.exit('--ns3_policy applies the OODA policy itself: drop --ns3_rule')\n"
 "    a.ns3_emergency = True\n"
 "if a.ns3_emergency and not a.ns3_live_obs: sys.exit('--ns3_emergency needs --ns3_live_obs')\n"),
("ap.add_argument('--ns3_emergency', action='store_true',",
 "ap.add_argument('--ns3_policy', action='store_true', help=\"'real model': apply the OODA policy (power budgets, pre-emption -> priority flow, interference coordination -> neighbour back-off), no RSRP rule; the enforcer only corrects\")\n"
 "ap.add_argument('--ns3_emergency', action='store_true',"),
])

patch('ns3_bridge.py', [
("        s.emergency = getattr(a, 'ns3_emergency', False)\n",
 "        s.emergency = getattr(a, 'ns3_emergency', False)\n"
 "        s.policy_mode = getattr(a, 'ns3_policy', False)\n"
 "        s.ppol, s.attempt, s.act_pol, s.backoff = {}, {}, {}, {}\n"
 "        s.nb_m = 600.0                                  # 'neighbouring site' = any other site within this distance\n"
 "        if s.policy_mode:\n"
 "            s.plog = open(os.path.join(s.D, 'policy_log.csv'), 'a'); s.plog.write('k,prio_sites,backoff_db_by_site\\n')\n"),
("            prio = sorted(site for site, t in new_tags.items() if t == 'emergency_preempt')\n"
 "            tmpp = os.path.join(s.D, f'prio_{k:04d}.tmp')\n",
 "            prio = sorted(site for site, t in new_tags.items() if t == 'emergency_preempt')\n"
 "        if s.policy_mode:                                  # the policy's own pre-emption and interference coordination\n"
 "            fresh = s.ppol.pop(k, {}); att = s.attempt.pop(k, set())\n"
 "            act = dict(fresh)\n"
 "            for site in att - set(fresh):                  # chain failed: keep this site's previous actions one more window\n"
 "                if site in s.act_pol: act[site] = s.act_pol[site]\n"
 "            s.act_pol = act\n"
 "            prio = sorted(site for site, (pe, st) in act.items() if pe)\n"
 "            s.backoff = {}\n"
 "            for site, (pe, st) in act.items():\n"
 "                f_ = C.OPT['strategy'].get(st, (1.0,))[0]\n"
 "                db = 10 * math.log10(f_) if f_ > 0 else 0.0\n"
 "                if db >= 0: continue\n"
 "                x0, y0 = C.CELL_SITES[site]\n"
 "                for o, (x1, y1) in enumerate(C.CELL_SITES):\n"
 "                    if o != site and o not in prio and math.hypot(x1 - x0, y1 - y0) <= s.nb_m: s.backoff[o] = min(s.backoff.get(o, 0.0), db)\n"
 "            s.plog.write(f\"{k},{' '.join(map(str, prio))},{' '.join(f'{o}:{v:.2f}' for o, v in sorted(s.backoff.items()))}\\n\"); s.plog.flush()\n"
 "        if s.emergency:\n"
 "            tmpp = os.path.join(s.D, f'prio_{k:04d}.tmp')\n"),
("                off += s.enf_res.get(site, 0.0) if site in s.last_delta else 0.0       # DRL enforcer residual (0 without --ns3_enforcer)\n",
 "                off += s.enf_res.get(site, 0.0) if site in s.last_delta else 0.0       # DRL enforcer residual (0 without --ns3_enforcer)\n"
 "                if s.policy_mode: off += s.backoff.get(site, 0.0)                     # neighbours' interference coordination\n"),
("        cells, ues = s._wait(k); s.cur_k, s.site = k, site\n",
 "        cells, ues = s._wait(k); s.cur_k, s.site = k, site\n"
 "        s.attempt.setdefault(k, set()).add(site)\n"),
("        s.pending.setdefault(s.cur_k, {})[s.site] = d; s.ptag.setdefault(s.cur_k, {})[s.site] = (ctx or {}).get('scenario_tag')\n",
 "        s.pending.setdefault(s.cur_k, {})[s.site] = d; s.ptag.setdefault(s.cur_k, {})[s.site] = (ctx or {}).get('scenario_tag')\n"
 "        s.ppol.setdefault(s.cur_k, {})[s.site] = (bool((pol.get('preemption') or {}).get('enabled')), (pol.get('interference_coordination') or {}).get('strategy', 'none'))\n"),
])
print('done: run the loop with --ns3_live_obs --ns3_policy (no --ns3_rule); ns-3 with --prioSched=1')
