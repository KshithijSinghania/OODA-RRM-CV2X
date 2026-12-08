#!/usr/bin/env python3
r"""Decide v3 training data = the v2 Decide data the current adapter (decide_cov2) was trained on + the handover-offset digit (compact3.py).

Every v2 Decide row keeps its prompt and its 12-digit CPLEX label; an 'ho=' field from a real D50 site-window is appended to the prompt and the
DRL agent's offset level for that site-window is appended to the label. The offset depends only on the ho field and the 12 digits only on the v2 fields,
so pairing a v2 row with a site-window adds no false dependence. Rows from training runs go with train rows; rows from the four held-out runs
(exp 15, exp2 21 and 27, exp3 43; fixed 6 Dec) go with val/test rows only. Site-windows not used by any v2 row get a row of their own in decide_S8.jsonl,
so every site-window is used exactly as its split says.

  python build_decide3.py --base ..\OODA_dcov2\data_compact2_dcov --ho ho_rows.csv --out ..\OODA_ho\data_compact3
Writes <out>\decide_S?.jsonl (same names as the base + S8). Nothing in --base is modified."""
import argparse, csv, glob, hashlib, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compact3 as C3

ap = argparse.ArgumentParser()
ap.add_argument('--base', required=True); ap.add_argument('--ho', required=True); ap.add_argument('--out', required=True)
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)
H = lambda s: int(hashlib.md5(s.encode()).hexdigest()[:12], 16)

ho = list(csv.DictReader(open(a.ho, encoding='utf-8')))
pool = {'train': [r for r in ho if r['split'] == 'train'], 'heldout': [r for r in ho if r['split'] == 'heldout']}
used = {'train': set(), 'heldout': set()}
base_by_split = {'train': [], 'heldout': []}
n_out = 0; counts = {}; skipped = {}

def make(r, h, rid):
    m = r['messages']; off = int(h['offset'])
    new = dict(r); new['id'] = rid
    new['messages'] = [{'role': 'system', 'content': C3.DECIDE_SYSTEM3}, {'role': 'user', 'content': m[1]['content'] + ' ' + h['ho']},
                       {'role': 'assistant', 'content': m[2]['content'] + str(C3.OFFSETS.index(off))}]
    new.update({'ho_run': f"{h['arm']}_s{h['seed']}", 'ho_k': int(h['k']), 'ho_site': int(h['site']), 'offset_db': off})
    return new

files = sorted(glob.glob(os.path.join(a.base, 'decide_S?.jsonl')))
if not files: sys.exit(f'no decide_S?.jsonl in {a.base}')
for f in files:
    name = os.path.basename(f); outp = []
    for line in open(f, encoding='utf-8-sig'):
        if not line.strip(): continue
        r = json.loads(line); c = r['messages'][2]['content'].strip()
        if len(c) != 12 or not c.isdigit():                # e.g. 'uncodable' rows: kept out, counted
            skipped[name] = skipped.get(name, 0) + 1; continue
        side = 'train' if r['split'] == 'train' else 'heldout'
        P = pool[side]; i = H(r['id']) % len(P); used[side].add(i); base_by_split[side].append(r)
        outp.append(make(r, P[i], r['id']))
    with open(os.path.join(a.out, name), 'w', encoding='utf-8') as fo:
        for r in outp: fo.write(json.dumps(r) + '\n')
    counts[name] = len(outp); n_out += len(outp)

extra = []                                               # site-windows no v2 row picked: one row each, paired with a v2 row of the same side
for side in ('train', 'heldout'):
    B = base_by_split[side]
    if not B: continue
    for i, h in enumerate(pool[side]):
        if i in used[side]: continue
        r = B[H(f"{h['arm']}-{h['seed']}-{h['k']}-{h['site']}") % len(B)]
        x = make(r, h, f"S8ho-{h['arm']}-s{h['seed']}-k{h['k']}-site{h['site']}")
        x['situation'] = 'S8'; x['split'] = 'train' if side == 'train' else 'test'
        extra.append(x)
with open(os.path.join(a.out, 'decide_S8.jsonl'), 'w', encoding='utf-8') as fo:
    for r in extra: fo.write(json.dumps(r) + '\n')
counts['decide_S8.jsonl'] = len(extra)

# report
allr = [json.loads(l) for f in glob.glob(os.path.join(a.out, 'decide_S?.jsonl')) for l in open(f, encoding='utf-8')]
by = {}
for r in allr: by.setdefault(r['split'], {}).setdefault(r['offset_db'], 0); by[r['split']][r['offset_db']] += 1
print('rows per file:', counts); print('v2 rows skipped (label not a 12-digit code):', skipped or 'none')
print('offset labels per split:', {k: dict(sorted(v.items())) for k, v in by.items()})
print('site-windows used: train', len(used['train']) + sum(1 for r in extra if r['split'] == 'train'), 'of', len(pool['train']),
      '| held-out', len(used['heldout']) + sum(1 for r in extra if r['split'] == 'test'), 'of', len(pool['heldout']))
leak = {r['ho_run'] for r in allr if r['split'] == 'train'} & {f"{h['arm']}_s{h['seed']}" for h in pool['heldout']}
print('held-out runs in train rows:', sorted(leak) or 'none')
print('example:', allr[0]['messages'][1]['content'], '->', allr[0]['messages'][2]['content'])
