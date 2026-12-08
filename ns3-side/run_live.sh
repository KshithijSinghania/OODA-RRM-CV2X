#!/bin/bash
S7="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --ambulanceId=AMBULANCE_01"
S5="--trajFile=traj_S5.csv --situation=S5 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320"
: > jobs_live.txt
for s in 1 2 3; do R=""; [ $s -gt 1 ] && R=" --RngRun=$s"
  for m in ooda oodac; do echo "live_s7_${m}_s$s|$S7$R" >> jobs_live.txt; echo "live_s5_${m}_s$s|$S5$R" >> jobs_live.txt; done
done
for n in $(cut -d'|' -f1 jobs_live.txt); do rm -rf /mnt/c/ns3ctrl/$n; mkdir -p /mnt/c/ns3ctrl/$n; done
mkdir -p chunk_logs
xargs -P 12 -d '\n' -I{} bash -c 'IFS="|" read -r n x <<< "$1"; ./ns3 run --no-build "indore-nr-12cell $x --ctrlDir=/mnt/c/ns3ctrl/$n --outPrefix=$n" > chunk_logs/$n.log 2>&1' _ {} < jobs_live.txt
cp live_*_5s.csv ~/exchange/results/
