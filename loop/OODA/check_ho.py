#!/usr/bin/env python3
r"""Agreement check of the fine-tuned Decide v3 against its teachers, on the TEST rows of build_decide3.py (held-out runs exp 15, exp2 21/27, exp3 43).
Pass rule (design doc, fixed before fine-tuning): offset digit agrees with the DRL teacher on >= 95 % of rows; the 12 v2 digits are reported
against the CPLEX labels as before.

  python ..\OODA\check_ho.py --data_dir ..\OODA_ho\data_compact3 --url http://127.0.0.1:8082 [--model meta-llama/Llama-3.2-3B-Instruct] [--n 0]"""
import argparse, collections, glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compact3 as C3
import llama_engine as LE
from transformers import AutoTokenizer

ap = argparse.ArgumentParser()
ap.add_argument('--data_dir', required=True); ap.add_argument('--url', required=True)
ap.add_argument('--model', default='meta-llama/Llama-3.2-3B-Instruct'); ap.add_argument('--n', type=int, default=0)
ap.add_argument('--out', default='check_ho.jsonl')
a = ap.parse_args()
rows = [json.loads(l) for f in sorted(glob.glob(os.path.join(a.data_dir, 'decide_S?.jsonl'))) for l in open(f, encoding='utf-8')]
rows = [r for r in rows if r['split'] == 'test']
if a.n: rows = rows[:a.n]
eng = LE.LlamaEngine({'decide': a.url}, AutoTokenizer.from_pretrained(a.model))
n = len(rows); ok13 = ok12 = okO = okOg = bad = 0; conf = collections.Counter(); busy = [0, 0]
with open(a.out, 'w', encoding='utf-8') as fo:
    for i, r in enumerate(rows):
        gold = r['messages'][2]['content']; txt = eng.gen('decide', r['messages'][:2], max_new=16)[0].strip()
        h = r['messages'][1]['content'].split('ho=')[1].split(','); site, veh = int(h[0]), int(h[1])
        valid = len(txt) == 13 and txt.isdigit() and int(txt[12]) < 4
        if not valid: bad += 1
        po = C3.OFFSETS[int(txt[12])] if valid else None; go = C3.OFFSETS[int(gold[12])]
        pg = C3.guard(site, veh, po)[0] if po is not None else 0
        ok13 += txt == gold; ok12 += txt[:12] == gold[:12]; okO += po == go; okOg += pg == go; conf[(go, po)] += 1
        if veh >= C3.BUSY: busy[0] += 1; busy[1] += po == go
        fo.write(json.dumps({'id': r['id'], 'gold': gold, 'pred': txt, 'site': site, 'veh': veh}) + '\n')
        if (i + 1) % 200 == 0: print(f'  {i + 1}/{n}', flush=True)
p = lambda x, d: f'{100 * x / max(d, 1):.1f} %'
print(f'test rows {n} (held-out runs only); malformed outputs {bad}')
print(f'  offset digit == DRL teacher          {p(okO, n)}   (after the support-rule guard {p(okOg, n)})   PASS >= 95 %: {"yes" if okO >= 0.95 * n else "NO"}')
print(f'  offset digit == teacher, busy sites  {p(busy[1], busy[0])}  ({busy[0]} rows with >= {C3.BUSY} vehicles)')
print(f'  12 v2 digits == CPLEX label          {p(ok12, n)}')
print(f'  all 13 digits                        {p(ok13, n)}')
print('  teacher offset -> model offset (counts):', dict(sorted(conf.items(), key=lambda x: (x[0][0], str(x[0][1])))))
print('per-row results written to', a.out)
