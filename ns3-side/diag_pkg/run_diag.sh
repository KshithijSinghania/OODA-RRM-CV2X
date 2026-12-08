#!/bin/bash
# Step A diagnostic runs (read-only logging, --diag=1).  usage:  ./diag_pkg/run_diag.sh def 4   or   ./diag_pkg/run_diag.sh loop 4
# Needs EM set exactly as for the earlier runs:  export EM=$(python3 emergency_ids.py <the same route file(s) as before>)
M=$1; S=$2; R=diag_${M}_s$S
[ -n "$EM" ] || { echo "set EM first (same as before)"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1"
X=""
if [ "$M" = loop ]; then mkdir -p /mnt/c/ns3ctrl/$R; X="--ctrlDir=/mnt/c/ns3ctrl/$R"; fi
nohup ./ns3 run --no-build "indore-nr-12cell $C0 --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R (log $R.log)"
