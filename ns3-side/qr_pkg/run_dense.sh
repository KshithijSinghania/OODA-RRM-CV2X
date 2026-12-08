#!/bin/bash
# Dense-scenario runs, profile P1, baseline A1u (DL OLLA + DDDSU + UL OLLA).
# usage: bash qr_pkg/run_dense.sh chk pre|post         10 s check on D1 (run 'pre' BEFORE patch_qrule.py, 'post' after)
#        bash qr_pkg/run_dense.sh <arm> <D1|D50|D120> <seed>
#        arms: a1u (URLLC first never) | on (URLLC first everywhere, always) | r0 (rule R0)
M=$1
EM=${EM:-$(python3 emergency_ids.py /mnt/c/ns3ctrl/ambulance.rou.xml 2>/dev/null)}
[ -n "$EM" ] || { echo "no emergency ids: export EM=AMBULANCE_01"; exit 1; }
base() { echo "--trajFile=traj_$1.csv --situation=$1 --tStart=90 --tEnd=$2 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1 --profile=1 --numerology=1 --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300 --tddPattern=DL|DL|DL|F|UL| --olla=1 --ulOlla=1"; }
if [ "$M" = chk ]; then
  R=qchk_$2; ./ns3 run --no-build "indore-nr-12cell $(base D1 100) --RngRun=4 --outPrefix=$R" > $R.log 2>&1
  grep -h "R0:\|uplink:" $R.log; tail -1 $R.log
  if [ "$2" = post ]; then for f in class_5s ns3_5s cells_5s; do cmp -s qchk_pre_$f.csv qchk_post_$f.csv && echo "$f identical" || echo "$f DIFFER"; done; fi
  exit 0
fi
D=$2; S=$3
case $M in a1u) X="" ;; on) X="--ufAll=1" ;; r0) X="--qRule=1" ;; *) echo "arm: a1u | on | r0"; exit 1 ;; esac
[ -f traj_$D.csv ] || { echo "traj_$D.csv missing"; exit 1; }
R=dn_${D}_${M}_s$S
nohup ./ns3 run --no-build "indore-nr-12cell $(base $D 200) --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R"
