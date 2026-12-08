#!/bin/bash
# usage: ./run_chunks.sh SITUATION TRAJ_CSV TOTAL_SECONDS [CHUNK=100] [PARALLEL=3]
# Run from the ns-3 root.  Chunk starting at t simulates [t-10, t+CHUNK] but only
# windows from t on are valid (the first 10 s are flagged warmup=1), so after
# dropping warmup rows the chunks tile the timeline with no gaps and no overlap.
S=$1; TRAJ=$2; TOTAL=$3; CH=${4:-100}; PAR=${5:-3}
mkdir -p chunk_logs
for ((t=0; t<TOTAL; t+=CH)); do echo $t; done | \
xargs -P "$PAR" -I{} bash -c '
  t=$1; ts=$(( t>=10 ? t-10 : 0 )); wu=$(( t>=10 ? 10 : 0 ))
  ./ns3 run --no-build "indore-nr-12cell --trajFile=$2 --situation=$3 --tStart=$ts --tEnd=$(( t + $4 )) --warmup=$wu --srsPeriodicity=320 --ambulanceId=AMBULANCE_01 --outPrefix=indore_$3_c$(printf %04d $t)" > chunk_logs/$3_c$t.log 2>&1
' _ {} "$TRAJ" "$S" "$CH"
