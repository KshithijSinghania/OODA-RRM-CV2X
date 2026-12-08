#!/bin/bash
# Step B2 runs (busy cells serve URLLC first). usage: bash b2_pkg/run_b2.sh t1 4 | t2 4 | t2b 4 | t3 4 | check <name>
#   t1   A1 + URLLC first in busy sites + oldest-first HARQ retransmissions        -> b2_t1_sN
#   t2   t1 + OLLA target 0.2 in busy sites                                         -> b2_t2_sN
#   t2b  t1 + OLLA target 0.3 in busy sites (development sweep)                     -> b2_t2b_sN
#   t3   t2 + RLC buffer 40960 B                                                    -> b2_t3_sN
#   check <name>  10 s run with --olla=1 and no B2 flag (compare before/after the rebuild)
M=$1; S=${2:-4}
[ -n "$EM" ] || { echo "set EM first:  export EM=AMBULANCE_01"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1 --olla=1"
T1="--urllcFirst=1 --harqOldest=1"
case $M in
  t1)  R=b2_t1_s$S;  X="$T1" ;;
  t2)  R=b2_t2_s$S;  X="$T1 --laBusyT=0.2" ;;
  t2b) R=b2_t2b_s$S; X="$T1 --laBusyT=0.3" ;;
  t3)  R=b2_t3_s$S;  X="$T1 --laBusyT=0.2 --rlcBuf=40960" ;;
  check) N=${2:-chk}; ./ns3 run --no-build "indore-nr-12cell ${C0/--tEnd=200/--tEnd=100} --RngRun=4 --outPrefix=$N" > $N.log 2>&1; echo "done $N"; exit 0 ;;
  *) echo "mode: t1 | t2 | t2b | t3 | check <name>"; exit 1 ;;
esac
nohup ./ns3 run --no-build "indore-nr-12cell $C0 --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R (log $R.log)"
