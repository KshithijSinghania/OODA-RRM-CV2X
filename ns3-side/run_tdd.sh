#!/bin/bash
# Fixed TDD pattern (DDDSU) runs. usage: bash run_tdd.sh p1 | p0a | p0b
#   p1  : P1 A0 + A1, seeds 5-6           -> td_p1_a0_sN, td_p1_a1_sN   (seed 4 = ck4a0_s4 / ck4a1_s4)
#   p0a : P0 A1, seeds 4-6                -> td_p0_a1_sN
#   p0b : P0 t1 (A1 + URLLC first + oldest-first retransmissions), seeds 4-6 -> td_p0_t1_sN
EM=${EM:-$(python3 emergency_ids.py /mnt/c/ns3ctrl/ambulance.rou.xml 2>/dev/null)}
[ -n "$EM" ] || { echo "set EM first: export EM=AMBULANCE_01"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1 --tddPattern=DL|DL|DL|F|UL|"
P1="--profile=1 --numerology=1 --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300"
go() { nohup ./ns3 run --no-build "indore-nr-12cell $C0 $2 --outPrefix=$1" > $1.log 2>&1 & echo "started $1"; }
case $1 in
  p1)  for S in 5 6; do go td_p1_a0_s$S "$P1 --RngRun=$S"; go td_p1_a1_s$S "$P1 --RngRun=$S --olla=1"; done ;;
  p0a) for S in 4 5 6; do go td_p0_a1_s$S "--RngRun=$S --olla=1"; done ;;
  p0b) for S in 4 5 6; do go td_p0_t1_s$S "--RngRun=$S --olla=1 --urllcFirst=1 --harqOldest=1"; done ;;
  p0c) for S in 4 5 6; do go td_p0_h_s$S "--RngRun=$S --olla=1 --harqOldest=1"; done ;;
  p0d) for S in 4 5 6; do go td_p0_u_s$S "--RngRun=$S --olla=1 --urllcFirst=1"; done ;;
  *) echo "mode: p1 | p0a | p0b | p0c | p0d"; exit 1 ;;
esac
