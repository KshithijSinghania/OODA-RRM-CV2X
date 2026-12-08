#!/bin/bash
# run from ns-3.48 root. 5 jobs: name|extra args
mkdir -p chunk_logs
BASE="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --ambulanceId=AMBULANCE_01"
printf '%s\n' \
 "sw_base|" \
 "sw_base_seed2|--RngRun=2" \
 "sw_base_seed3|--RngRun=3" \
 "sw_low|--txMacro=31 --txRsu=24" \
 "sw_high|--txMacro=43 --txRsu=36" | \
xargs -P 5 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
