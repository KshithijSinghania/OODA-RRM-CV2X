#!/usr/bin/env python3
"""Merge chunked ns-3 outputs into one file per situation.
usage: python3 merge_chunks.py S3 [dir=.] [chunk_len=100]
Reads  indore_<S>_cNNNN_ns3_5s.csv / _cells_5s.csv ; writes
       indore_<S>_ns3_5s_merged.csv / indore_<S>_cells_5s_merged.csv
Drops warmup=1 rows and windows shorter than 5 s, then checks for gaps/duplicates."""
import sys, glob, os, re
import pandas as pd

S = sys.argv[1]; D = sys.argv[2] if len(sys.argv) > 2 else "."; CH = float(sys.argv[3]) if len(sys.argv) > 3 else 100.0

def load(kind):
    files = sorted(glob.glob(os.path.join(D, f"indore_{S}_c[0-9][0-9][0-9][0-9]_{kind}_5s.csv")))
    parts = []
    for f in files:
        c = int(re.search(r"_c(\d{4})_", f).group(1))
        df = pd.read_csv(f)
        df["chunk"] = c
        parts.append(df)
    return files, (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame())

for kind, key in (("ns3", ["vehicle_id", "window_start"]), ("cells", ["cell", "window_start"])):
    files, df = load(kind)
    if df.empty:
        print(f"[{kind}] no chunk files found"); continue
    n0 = len(df)
    df = df[(df.warmup == 0) & ((df.window_end - df.window_start) > 4.999)]
    # a chunk only owns [chunk, chunk+CH): drops the extra window at the chunk end, if any
    df = df[(df.window_start >= df.chunk) & (df.window_start < df.chunk + CH)]
    df = df.sort_values(["window_start"] + key[:1]).reset_index(drop=True)
    dups = df.duplicated(key).sum()
    starts = sorted(df.window_start.unique())
    gaps = [(a, b) for a, b in zip(starts, starts[1:]) if b - a > 5.001]
    out = os.path.join(D, f"indore_{S}_{'ns3' if kind=='ns3' else 'cells'}_5s_merged.csv")
    df.drop(columns=["chunk", "warmup"]).to_csv(out, index=False)
    print(f"[{kind}] {len(files)} chunk files, {n0} rows -> {len(df)} kept | windows {starts[0]:.0f}-{starts[-1]+5:.0f} s "
          f"| duplicates {dups} | gaps {gaps if gaps else 'none'} -> {out}")
