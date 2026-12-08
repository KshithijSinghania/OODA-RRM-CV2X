#!/bin/bash
# Pre-lock checks (11 runs). usage: bash ck_pkg/run_checks.sh all | c3 | c12 | c4 | check <name>
#   C3  (P0, seeds 4-6): A1 + URLLC-first only -> ck3u_sN ; A1 + oldest-first retransmissions only -> ck3h_sN
#   C12 (P1, seeds 4-6): A1 + stricter 1 % target for protected vehicles (B1 controller) -> ck12_sN
#   C4  (P1, seed 4)   : fixed TDD pattern DDDSU, A0 -> ck4a0_s4 and A1 -> ck4a1_s4
#   check <name>: 10 s P0 run with --olla=1 and no new flag (compare with post_chk3 after the rebuild)
EM=${EM:-$(python3 emergency_ids.py /mnt/c/ns3ctrl/ambulance.rou.xml 2>/dev/null)}
[ -n "$EM" ] || { echo "no emergency ids: run  export EM=\$(python3 emergency_ids.py <route file>)"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1"
P1="--profile=1 --numerology=1 --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300"
go() { nohup ./ns3 run --no-build "indore-nr-12cell $C0 $2 --outPrefix=$1" > $1.log 2>&1 & echo "started $1"; }
c3()  { for S in 4 5 6; do go ck3u_s$S "--RngRun=$S --olla=1 --urllcFirst=1"; go ck3h_s$S "--RngRun=$S --olla=1 --harqOldest=1"; done; }
c12() { for S in 4 5 6; do go ck12_s$S "$P1 --RngRun=$S --olla=1 --laCtrl=1"; done; }
c4()  { go ck4a0_s4 "$P1 --RngRun=4 --tddPattern=DL|DL|DL|F|UL|"; go ck4a1_s4 "$P1 --RngRun=4 --olla=1 --tddPattern=DL|DL|DL|F|UL|"; }
case $1 in
  all) c3; c12; c4 ;;
  c3) c3 ;; c12) c12 ;; c4) c4 ;;
  check) N=${2:-chk}; ./ns3 run --no-build "indore-nr-12cell ${C0/--tEnd=200/--tEnd=100} --olla=1 --RngRun=4 --outPrefix=$N" > $N.log 2>&1; echo "done $N" ;;
  *) echo "mode: all | c3 | c12 | c4 | check <name>"; exit 1 ;;
esac
