#!/usr/bin/env python3
"""Per-class jitter in <outPrefix>_class_5s.csv (secondary measure, agreed 2026-12-05 before any test run).
Adds one column, mean_jitter_ms, at the END of each row (after warmup), so existing scripts that read by column name are unaffected.
Definition = the one already used for the URLLC downlink flow in _ns3_5s.csv: FlowMonitor jitterSum increase in the window
(sum of |delay difference| between consecutive received packets of the flow) / packets received in the window, in ms.
No flag; changes no traffic, scheduling or control - output only.
usage:  python3 jit_pkg/patch_jitter.py scratch/indore-nr-12cell.cc   then ./ns3 build
Writes .bak_jit first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'mean_jitter_ms\\n"' in s and 'prevCls; // txP, rxP, txB, rxB, delaySum, jitterSum' in s: sys.exit('already patched')
reps = [
    ('static std::map<FlowId, std::array<double, 5>> prevCls; // txP, rxP, txB, rxB, delaySum\n',
     'static std::map<FlowId, std::array<double, 6>> prevCls; // txP, rxP, txB, rxB, delaySum, jitterSum (patch_jitter.py)\n'),
    ('            const double dly = fs.delaySum.GetSeconds() - pv[4];\n'
     '            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds()};\n',
     '            const double dly = fs.delaySum.GetSeconds() - pv[4];\n'
     '            const double jit = fs.jitterSum.GetSeconds() - pv[5]; // patch_jitter.py\n'
     '            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds(),\n'
     '                  fs.jitterSum.GetSeconds()};\n'),
    ('                  << rxB * 8.0 / (we - ws) / 1e6 << "," << ServingSite(i) << "," << (we <= g_warmup ? 1 : 0) << "\\n";\n',
     '                  << rxB * 8.0 / (we - ws) / 1e6 << "," << ServingSite(i) << "," << (we <= g_warmup ? 1 : 0) << ","\n'
     '                  << (rxP > 1 ? 1000.0 * jit / rxP : 0.0) << "\\n"; // mean_jitter_ms (patch_jitter.py)\n'),
    ('                 "throughput_mbps,serving_cell,warmup\\n";\n',
     '                 "throughput_mbps,serving_cell,warmup,mean_jitter_ms\\n"; // patch_jitter.py\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_jit'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
