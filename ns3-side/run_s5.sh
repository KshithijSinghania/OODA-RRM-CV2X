#!/bin/bash
mkdir -p chunk_logs
BASE="--trajFile=traj_S5.csv --situation=S5 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320"
J=("s5_base|" "s5_m6|--txMacro=31 --txRsu=24" "s5_m11|--txMacro=26.25 --txRsu=19.25"
   "s5_m13|--txMacro=24 --txRsu=17" "s5_m15|--txMacro=22 --txRsu=15" "s5_gold|--powerSchedule=sched_S5_gold.csv")
printf '%s\n' "${J[@]}" | xargs -P 6 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
cp s5_*_5s.csv ~/exchange/results/
