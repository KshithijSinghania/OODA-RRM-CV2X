import csv, os, sys, time, shutil
SRC, RES, D = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(D, exist_ok=True)
extra = {}
for r in csv.DictReader(open(RES)):
    extra[(r['vehicle_id'], round(float(r['window_start']), 1))] = (r['mean_jitter_ms'], r['tx_bytes'], r['rx_bytes'], r['speed_mps'])
k = 0
while os.path.exists(os.path.join(SRC, f'req_{k:04d}_cell.csv')):
    cells = list(csv.DictReader(open(os.path.join(SRC, f'req_{k:04d}_cell.csv'))))
    ws = round(float(cells[0]['t_start']), 1)
    shutil.copy(os.path.join(SRC, f'req_{k:04d}_cell.csv'), os.path.join(D, f'req_{k:04d}_cell.csv'))
    rows = list(csv.DictReader(open(os.path.join(SRC, f'req_{k:04d}_ue.csv'))))
    with open(os.path.join(D, f'req_{k:04d}_ue.csv'), 'w', newline='') as f:
        w = csv.writer(f); w.writerow(list(rows[0].keys()) + ['mean_jitter_ms', 'tx_bytes', 'rx_bytes', 'speed_mps'] if rows else [])
        for r in rows: w.writerow(list(r.values()) + list(extra.get((r['vehicle_id'], ws), ('', '', '', ''))))
    open(os.path.join(D, f'req_{k:04d}.ready'), 'w').write(str(ws + 5))
    t0 = time.time()
    while not os.path.exists(os.path.join(D, f'resp_{k:04d}.csv')):
        if time.time() - t0 > 120: sys.exit(f'controller did not answer window {k}')
        time.sleep(0.05)
    k += 1
open(os.path.join(D, 'end.flag'), 'w').write('end')
print('replay ns-3: served', k, 'windows')
