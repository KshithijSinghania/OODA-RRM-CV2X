#!/bin/bash
mkdir -p chunk_logs
BASE="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --ambulanceId=AMBULANCE_01"
J=("hp_m9_s2|--RngRun=2 --txMacro=28 --txRsu=21" "hp_m9_s3|--RngRun=3 --txMacro=28 --txRsu=21"
   "hp_m6_s2|--RngRun=2 --txMacro=31 --txRsu=24" "hp_m6_s3|--RngRun=3 --txMacro=31 --txRsu=24"
   "hp_static13_s2|--RngRun=2 --txMacro=24 --txRsu=17" "hp_static13_s3|--RngRun=3 --txMacro=24 --txRsu=17")
printf '%s\n' "${J[@]}" | xargs -P 6 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
cp hp_*_5s.csv ~/exchange/results/
