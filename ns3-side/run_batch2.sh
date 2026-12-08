#!/bin/bash
mkdir -p chunk_logs
BASE="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --ambulanceId=AMBULANCE_01"
J=("b2_ctrl|--powerSchedule=sched_ctrl.csv" "b2_gold|--powerSchedule=sched_gold.csv" "b2_static11|--txMacro=26.25 --txRsu=19.25" "b2_static13|--txMacro=24 --txRsu=17")
[ -f sched_chain.csv ] && J+=("b2_chain|--powerSchedule=sched_chain.csv")
printf '%s\n' "${J[@]}" | xargs -P 5 -I{} bash -c '
  n=${1%%|*}; x=${1#*|}
  ./ns3 run --no-build "indore-nr-12cell '"$BASE"' $x --outPrefix=$n" > chunk_logs/$n.log 2>&1
' _ {}
