#!/bin/bash
# usage: ./run_chunks_range.sh S TRAJ START END CH PAR
S=$1; TRAJ=$2; A=$3; B=$4; CH=$5; PAR=$6
mkdir -p chunk_logs
for ((t=A; t<B; t+=CH)); do echo $t; done | \
xargs -P "$PAR" -I{} bash -c '
  t=$1; ts=$(( t-10 )); wu=10
  ./ns3 run --no-build "indore-nr-12cell --trajFile=$2 --situation=$3 --tStart=$ts --tEnd=$(( t + $4 )) --warmup=$wu --srsPeriodicity=320 --outPrefix=indore_$3_c$(printf %04d $t)" > chunk_logs/$3_c$t.log 2>&1
' _ {} "$TRAJ" "$S" "$CH"
