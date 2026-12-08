#!/usr/bin/env python3
"""Phase 2 calibration: random per-cell power schedule (a randomised experiment, so effects of power are causal).
Every cell, every 5 s window from tStart to tEnd: an offset drawn independently and uniformly from 0, -3, -6, -9, -12 dB
below its default (macro 37 dBm, RSUs 30 dBm). Its own random generator (seeded by --seed), independent of ns-3's RngRun.
usage: python3 make_explore.py --seed 4 > explore_s4.csv      (then ns-3 --powerSchedule=explore_s4.csv)"""
import argparse, random
ap = argparse.ArgumentParser(); ap.add_argument('--seed', type=int, required=True)
ap.add_argument('--tStart', type=float, default=90); ap.add_argument('--tEnd', type=float, default=200); ap.add_argument('--win', type=float, default=5)
ap.add_argument('--sites', type=int, default=12); a = ap.parse_args()
rng = random.Random(f'explore-{a.seed}'); t = a.tStart
print('t,site,dbm')
while t < a.tEnd - 1e-9:
    for s in range(a.sites):
        print(f'{t:.1f},{s},{(37.0 if s == 0 else 30.0) + rng.choice([0, -3, -6, -9, -12]):.1f}')
    t += a.win
