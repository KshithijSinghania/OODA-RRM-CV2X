#!/bin/bash
mkdir -p chunk_logs
BASE="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --ambulanceId=AMBULANCE_01"
J=("hp_gold_s2|--RngRun=2 --powerSchedule=sched_gold.csv" "hp_gold_s3|--RngRun=3 --powerSchedule=sched_gold.csv"
   "hp_chain_s2|--RngRun=2 --powerSchedule=sched_chain.csv" "hp_chain_s3|--RngRun=3 --powerSchedule=sched_chain.csv"
   "hp_static11_s2|--RngRun=2 --txMacro=26.25 --txRsu=19.25" "hp_static11_s3|--RngRun=3 --txMacro=26.25 --txRsu=19.25"
   "hp_m3|--txMacro=34 --txRsu=27" "hp_m9|--txMacro=28 --txRsu=21" "hp_m15|--txMacro=22 --txRsu=15" "hp_m18|--txMacro=19 --txRsu=12")
printf '%s\n' "${J[@]}" | xargs -P 10 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
cp hp_*_5s.csv ~/exchange/results/
