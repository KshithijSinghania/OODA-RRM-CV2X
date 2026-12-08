#!/bin/bash
# Uplink diagnosis + UL OLLA check, profile P1, fixed TDD DDDSU, DL OLLA on (= A1). usage: bash ul_pkg/run_ul.sh test | a1 4 | ul 4
#   test  10 s run with UL diagnostics + UL OLLA, to check the build (prints the uplink line, lists the new files)
#   a1    A1 + UL diagnostics (read-only)      -> u_a1_sN   (must match the earlier A1 runs exactly)
#   ul    A1 + UL OLLA + UL diagnostics        -> u_ul_sN
M=$1; S=${2:-4}
EM=${EM:-$(python3 emergency_ids.py /mnt/c/ns3ctrl/ambulance.rou.xml 2>/dev/null)}
[ -n "$EM" ] || { echo "no emergency ids: run  export EM=\$(python3 emergency_ids.py <route file>)"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1"
P1="--profile=1 --numerology=1 --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300 --tddPattern=DL|DL|DL|F|UL| --olla=1"
case $M in
  a1) R=u_a1_s$S; X="--ulDiag=1" ;;
  ul) R=u_ul_s$S; X="--ulDiag=1 --ulOlla=1" ;;
  test) ./ns3 run --no-build "indore-nr-12cell ${C0/--tEnd=200/--tEnd=100} $P1 --RngRun=4 --ulDiag=1 --ulOlla=1 --outPrefix=ultest" > ultest.log 2>&1
        grep -h "TDD pattern\|uplink:\|profile P1" ultest.log; wc -l ultest_ul_tb.csv ultest_ul_veh_5s.csv; tail -3 ultest.log; exit 0 ;;
  *) echo "mode: test | a1 | ul"; exit 1 ;;
esac
nohup ./ns3 run --no-build "indore-nr-12cell $C0 $P1 --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R (log $R.log)"
