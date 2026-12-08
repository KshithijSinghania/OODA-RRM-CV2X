#!/usr/bin/env python3
"""LIVE Observe needs four more per-vehicle values in the closed-loop request file req_KKKK_ue.csv:
mean_jitter_ms, tx_bytes, rx_bytes (all already computed by FlowMonitor in the window loop) and speed_mps (the SUMO
trajectory speed ns-3 already writes to the 5 s results CSV). Nothing else changes; the bridge reads columns by name,
so the old loop keeps working with the new file.
usage (apply after patch_ctrl_loop.py):  python3 patch_ctrl_live.py scratch/indore-nr-12cell.cc   (writes .bak_live first)"""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'mean_jitter_ms,tx_bytes,rx_bytes,speed_mps' in s: sys.exit('already patched')
if 'ctrlDir' not in s: sys.exit('apply patch_ctrl_loop.py first')
reps = [
    ('                  << sinr << "," << pos.x << "," << pos.y << "," << hoCnt << "\\n";',
     '                  << sinr << "," << pos.x << "," << pos.y << "," << hoCnt << "," << mjit << "," << txB << "," << rxB << ","\n'
     '                  << ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << "\\n";'),
    ('"vehicle_id,cell,tx_packets,rx_packets,loss_pct,mean_delay_ms,rsrp_dbm,sinr_db,x,y,handovers\\n"',
     '"vehicle_id,cell,tx_packets,rx_packets,loss_pct,mean_delay_ms,rsrp_dbm,sinr_db,x,y,handovers,mean_jitter_ms,tx_bytes,rx_bytes,speed_mps\\n"'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once:\n{old[:100]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_live'); open(p, 'w').write(s)
print('patched', p, '- rebuild ns-3 (./ns3 build) before the next run')
