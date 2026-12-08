#!/usr/bin/env python3
r"""Decide v3 in the live loop: Decide's 13th digit (compact3.py) sets each decided site's handover offset; the bridge writes cio_KKKK.csv from it.
Patches ooda_loop.py and ns3_bridge.py in place (writes .bak_ho first; refuses to run twice). New flag --decide_ho; without it both files behave as before.
  python patch_ho_loop.py            (run inside the OODA folder)
ns-3 must run with --cioCtrl=1 --obsAll=1 (the offset features are read from req_KKKK_load.csv and the all-vehicle req_KKKK_ue.csv, as in exploration)."""
import os, shutil, sys
HERE = os.path.dirname(os.path.abspath(__file__))
L, B = os.path.join(HERE, 'ooda_loop.py'), os.path.join(HERE, 'ns3_bridge.py')
sl, sb = open(L, encoding='utf-8').read(), open(B, encoding='utf-8').read()
if '--decide_ho' in sl or 'ho_features' in sb: sys.exit('already patched')

DEC_OLD = ("        pol, ok3, dt, raw = hop('decide', g2['messages'][0]['content'], C2.decide_input2(ctx, obs) if V2 else up, g2['messages'][2]['content'],\n"
           "                                decoder=((lambda t, ctx=ctx: C2.decode_decide2(t, ctx, CB, PID)) if V2 else (lambda t, ctx=ctx: K.decode_decide(t, ctx, PID))) if a.compact else None)\n")
DEC_NEW = ("        if a.decide_ho:                                       # Decide v3 (patch_ho_loop.py): v2 input + ho= field, 13-digit code (12 v2 digits + offset level)\n"
           "            C3.LAST_OFF = None\n"
           "            pol, ok3, dt, raw = hop('decide', g2['messages'][0]['content'], C3.decide_input3(ctx, obs, CL.ho_features()), g2['messages'][2]['content'],\n"
           "                                    decoder=lambda t, ctx=ctx: C3.decode_decide3(t, ctx, CB, PID))\n"
           "        else:\n"
           "            pol, ok3, dt, raw = hop('decide', g2['messages'][0]['content'], C2.decide_input2(ctx, obs) if V2 else up, g2['messages'][2]['content'],\n"
           "                                    decoder=((lambda t, ctx=ctx: C2.decode_decide2(t, ctx, CB, PID)) if V2 else (lambda t, ctx=ctx: K.decode_decide(t, ctx, PID))) if a.compact else None)\n")
loop_reps = [
    ("ap.add_argument('--ns3_cio', ",
     "ap.add_argument('--decide_ho', action='store_true', help='Decide v3 (compact3.py; patch_ho_loop.py): Decide also outputs each site\\'s handover offset (13th digit, DRL-teacher labels); the bridge writes cio_KKKK.csv from it. Needs --compact2 --cl_mode ns3 --ns3_live_obs; ns-3 --cioCtrl=1 --obsAll=1; not with --ns3_cio')\n"
     "ap.add_argument('--ns3_cio', "),
    ("CB = C2.load_codebook() if V2 else None\n",
     "CB = C2.load_codebook() if V2 else None\n"
     "import compact3 as C3                                   # patch_ho_loop.py\n"
     "if a.decide_ho and not (V2 and a.cl_mode == 'ns3' and a.ns3_live_obs): sys.exit('--decide_ho needs --compact2 --cl_mode ns3 --ns3_live_obs')\n"
     "if a.decide_ho and a.ns3_cio: sys.exit('--decide_ho replaces the --ns3_cio rule: use one of them')\n"),
    ("'decide': C2.DECIDE_SYSTEM2, 'act': C2.ACT_SYSTEM2}",
     "'decide': (C3.DECIDE_SYSTEM3 if a.decide_ho else C2.DECIDE_SYSTEM2), 'act': C2.ACT_SYSTEM2}"),
    (DEC_OLD, DEC_NEW),
    ("        if CL: tr['cl'] = CL.set_policy(pol, ctx)\n",
     "        if CL: tr['cl'] = CL.set_policy(pol, ctx)\n"
     "        if a.decide_ho: tr['ho'] = CL.set_offset(C3.LAST_OFF)  # patch_ho_loop.py\n"),
]
bridge_reps = [
    ("import os, re, csv, json, math, time\nimport config as C\n",
     "import os, re, csv, json, math, time\nimport config as C\nimport compact3 as C3                                   # patch_ho_loop.py\n"),
    ("        s.cio = _Cio(s.D) if getattr(a, 'ns3_cio', False) else None          # patch_cio_loop.py\n",
     "        s.cio = _Cio(s.D) if getattr(a, 'ns3_cio', False) else None          # patch_cio_loop.py\n"
     "        s.ho_on = getattr(a, 'decide_ho', False); s.pcio, s.ho_off, s.ho_last, s.ho_feat, s.ho_cur = {}, {}, {}, {}, None   # patch_ho_loop.py\n"
     "        if s.ho_on:\n"
     "            os.makedirs(s.D, exist_ok=True)\n"
     "            s.ho_log = open(os.path.join(s.D, 'ho_log.csv'), 'a'); s.ho_log.write('k,site,ho,llm_db,applied_db,guard\\n'); s.ho_log.flush()\n"),
    ("        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n",
     "        if s.ho_on:                                        # patch_ho_loop.py: offsets for the next window from Decide's 13th digit, BEFORE resp_k\n"
     "            for site, v in s.pcio.pop(k, {}).items(): s.ho_off[site] = v; s.ho_last[site] = k\n"
     "            for site in list(s.ho_last):                   # no valid decision for more than s.hold windows: back to 0 dB\n"
     "                if k - s.ho_last[site] > s.hold: s.ho_last.pop(site); s.ho_off.pop(site, None)\n"
     "            tmpc = os.path.join(s.D, f'cio_{k:04d}.tmp')\n"
     "            with open(tmpc, 'w') as f: f.write('site,cio_db\\n' + ''.join(f'{x},{float(s.ho_off.get(x, 0.0)):.1f}\\n' for x in range(len(C.CELL_SITES))))\n"
     "            os.replace(tmpc, os.path.join(s.D, f'cio_{k:04d}.csv'))\n"
     "        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d\n"),
    ("    def live_obs(s, obs):\n",
     "    def ho_features(s):                                    # patch_ho_loop.py: the ho= input of the current (window, site), rounded as in training\n"
     "        k = s.cur_k\n"
     "        if k not in s.ho_feat:\n"
     "            lp = os.path.join(s.D, f'req_{k:04d}_load.csv'); pp = os.path.join(s.D, f'req_{k - 1:04d}_load.csv')\n"
     "            load = list(csv.DictReader(open(lp))) if os.path.exists(lp) else []\n"
     "            prev = {int(float(r['site'])): C3._r(r['vehicles']) for r in csv.DictReader(open(pp))} if k > 0 and os.path.exists(pp) else None\n"
     "            s.ho_feat[k] = C3.ho_features(load, s._wait(k)[1], prev)\n"
     "        s.ho_cur = s.ho_feat[k].get(s.site) or dict(site=s.site, veh=0, dveh=0, q=0, hol=0, loss=0, nb=None, off=0)\n"
     "        return s.ho_cur\n"
     "    def set_offset(s, off):                                # patch_ho_loop.py: Decide's offset for this site, applied in the next window (support-rule guard)\n"
     "        if off is None or s.ho_cur is None: return None\n"
     "        ap, fired = C3.guard(s.site, s.ho_cur['veh'], off)\n"
     "        s.pcio.setdefault(s.cur_k, {})[s.site] = ap\n"
     "        s.ho_log.write(f'{s.cur_k},{s.site},\"{C3.ho_str(s.ho_cur)}\",{off},{ap},{int(fired)}\\n'); s.ho_log.flush()\n"
     "        return {'llm_db': off, 'applied_db': ap, 'guard': fired}\n"
     "    def live_obs(s, obs):\n"),
]
for name, s, reps in (('ooda_loop.py', sl, loop_reps), ('ns3_bridge.py', sb, bridge_reps)):
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{name}: anchor found {s.count(old)} times, expected 1:\n{old[:120]}\n(send me the file; nothing was changed)')
for old, new in loop_reps: sl = sl.replace(old, new)
for old, new in bridge_reps: sb = sb.replace(old, new)
shutil.copy(L, L + '.bak_ho'); shutil.copy(B, B + '.bak_ho')
open(L, 'w', encoding='utf-8').write(sl); open(B, 'w', encoding='utf-8').write(sb)
print('patched ooda_loop.py and ns3_bridge.py (backups *.bak_ho). New flag: --decide_ho')
