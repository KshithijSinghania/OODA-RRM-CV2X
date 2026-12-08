#!/bin/bash
mkdir -p chunk_logs
BASE="--trajFile=traj_S5.csv --situation=S5 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320"
J=("s5_base_s2|--RngRun=2" "s5_base_s3|--RngRun=3" "s5_m6_s2|--RngRun=2 --txMacro=31 --txRsu=24" "s5_m6_s3|--RngRun=3 --txMacro=31 --txRsu=24"
   "s5_m13_s2|--RngRun=2 --txMacro=24 --txRsu=17" "s5_m13_s3|--RngRun=3 --txMacro=24 --txRsu=17"
   "s5_gold_s2|--RngRun=2 --powerSchedule=sched_S5_gold.csv" "s5_gold_s3|--RngRun=3 --powerSchedule=sched_S5_gold.csv"
   "s5_m3|--txMacro=34 --txRsu=27" "s5_m9|--txMacro=28 --txRsu=21")
printf '%s\n' "${J[@]}" | xargs -P 10 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
cp s5_*_5s.csv ~/exchange/results/
