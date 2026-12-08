#!/usr/bin/env python3
r"""Reference for check_ho.py's '12 v2 digits' line: the OLD Decide (decide_cov2) on the SAME test rows, with the ho= field removed and the v2 system
prompt, scored against the same CPLEX labels. Tells whether the v3 fine-tune kept, lost or gained accuracy on the 12 existing digits.

  (Decide server on 8082 running gguf\decide_cov2-Q4_K_M.gguf)
  python ..\OODA\check_v2.py --data_dir ..\OODA_ho\data_compact3 --url http://127.0.0.1:8082"""
import argparse, glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llama_engine as LE
from transformers import AutoTokenizer
SYS2 = "DECIDE agent (C-V2X radio resource manager). Output only the 12-digit policy code: URLLC share, eMBB share, power levels, strategy, MEC shares."
ap = argparse.ArgumentParser()
ap.add_argument('--data_dir', required=True); ap.add_argument('--url', required=True)
ap.add_argument('--model', default='meta-llama/Llama-3.2-3B-Instruct'); ap.add_argument('--n', type=int, default=0)
a = ap.parse_args()
rows = [json.loads(l) for f in sorted(glob.glob(os.path.join(a.data_dir, 'decide_S?.jsonl'))) for l in open(f, encoding='utf-8')]
rows = [r for r in rows if r['split'] == 'test']
if a.n: rows = rows[:a.n]
eng = LE.LlamaEngine({'decide': a.url}, AutoTokenizer.from_pretrained(a.model))
ok = bad = 0
for i, r in enumerate(rows):
    user = r['messages'][1]['content'].rsplit(' ho=', 1)[0]; gold = r['messages'][2]['content'][:12]
    txt = eng.gen('decide', [{'role': 'system', 'content': SYS2}, {'role': 'user', 'content': user}], max_new=16)[0].strip()
    bad += not (len(txt) == 12 and txt.isdigit()); ok += txt == gold
    if (i + 1) % 400 == 0: print(f'  {i + 1}/{len(rows)}', flush=True)
print(f'OLD decide_cov2 on the same {len(rows)} test rows (no ho field): 12 v2 digits == CPLEX label {100 * ok / max(len(rows), 1):.1f} %   malformed {bad}')
