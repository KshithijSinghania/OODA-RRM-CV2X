#!/bin/bash
# Profile P1 runs (proposal-aligned traffic, 30 MHz at 5.89 GHz). usage: bash p1_pkg/run_p1.sh a0 4 | a1 4 | t2 4 | test
#   a0  default                                   -> p1_a0_sN
#   a1  default + standard OLLA                   -> p1_a1_sN
#   t2  A1 + URLLC first + oldest-first HARQ + busy-site target 0.2   -> p1_t2_sN
#   test  10 s P1 run to check the setup (prints the class split)
# Numerology: NUM (default 1), e.g.  NUM=0 bash p1_pkg/run_p1.sh a0 4
M=$1; S=${2:-4}; NUM=${NUM:-1}
EM=${EM:-$(python3 emergency_ids.py /mnt/c/ns3ctrl/ambulance.rou.xml 2>/dev/null)}
[ -n "$EM" ] || { echo "no emergency ids: run  export EM=\$(python3 emergency_ids.py <route file>)"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1"
P1="--profile=1 --numerology=$NUM --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300"
T2="--olla=1 --urllcFirst=1 --harqOldest=1 --laBusyT=0.2"
case $M in
  a0) R=p1_a0_s$S; X="" ;;
  a1) R=p1_a1_s$S; X="--olla=1" ;;
  t2) R=p1_t2_s$S; X="$T2" ;;
  test) ./ns3 run --no-build "indore-nr-12cell ${C0/--tEnd=200/--tEnd=100} $P1 --RngRun=4 --outPrefix=p1test" > p1test.log 2>&1; grep -h "profile P1\|diag " p1test.log; exit 0 ;;
  *) echo "mode: a0 | a1 | t2 | test"; exit 1 ;;
esac
nohup ./ns3 run --no-build "indore-nr-12cell $C0 $P1 --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R (numerology $NUM, log $R.log)"
