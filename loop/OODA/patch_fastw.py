#!/usr/bin/env python3
"""OODA policy -> per-tick fast layer:  python patch_fastw.py   (OODA folder, AFTER patch_hold.py and patch_pmap.py)
--ns3_fast: after each window the bridge writes fast_KKKK.csv ('site,w_urllc,w_embb', before resp_KKKK.csv) with each
decided cell's Orient qos_weights; ns-3 (--fastMode=2) uses them as the class weights of that cell's predicted loss.
A cell keeps its weights while its plan is held (--ns3_hold), then drops back to equal weights. Writes .bak_fastw."""
import shutil, sys
def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_fast' in s: sys.exit(f'{path}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_fastw'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)
patch('ooda_loop.py', [
("ap.add_argument('--ns3_hold',",
 "ap.add_argument('--ns3_fast', action='store_true', help='write fast_KKKK.csv (per-cell Orient class weights) for the ns-3 per-tick fast layer (--fastMode=2)')\n"
 "ap.add_argument('--ns3_hold',"),
])
patch('ns3_bridge.py', [
("        s.hold = getattr(a, 'ns3_hold', 1);",
 "        s.fast_on = getattr(a, 'ns3_fast', False); s.pfw, s.fw = {}, {}\n        s.hold = getattr(a, 'ns3_hold', 1);"),
("s.prb.pop(site, None); s.uepow.pop(site, None);",
 "s.prb.pop(site, None); s.uepow.pop(site, None); s.fw.pop(site, None); s.pfw.get(k, {}).pop(site, None);"),
("            if s.prb_on:",
 "            if s.fast_on:                                  # class weights for the per-tick fast layer\n"
 "                s.fw.update(s.pfw.pop(k, {}))\n"
 "                tmpf = os.path.join(s.D, f'fast_{k:04d}.tmp')\n"
 "                with open(tmpf, 'w') as f: f.write('site,w_urllc,w_embb\\n' + ''.join(f'{x},{u:.3f},{e:.3f}\\n' for x, (u, e) in sorted(s.fw.items())))\n"
 "                os.replace(tmpf, os.path.join(s.D, f'fast_{k:04d}.csv'))\n"
 "            if s.prb_on:"),
("        s.pprb.setdefault(s.cur_k, {})[s.site] = (",
 "        _w = (ctx or {}).get('qos_weights') or {}\n"
 "        if 'urllc' in _w and 'embb' in _w: s.pfw.setdefault(s.cur_k, {})[s.site] = (float(_w['urllc']), float(_w['embb']))\n"
 "        s.pprb.setdefault(s.cur_k, {})[s.site] = ("),
])
print('done: add --ns3_fast; ns-3 with --fastMode=2 --fastModel=fast_model.csv')
