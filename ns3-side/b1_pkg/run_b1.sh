#!/bin/bash
# Step B1 runs.  usage:  bash b1_pkg/run_b1.sh a1 4 | ctrl 4 | loopctrl 4 | check
#   a1        default + standard OLLA (target 10 %)                 -> b1_a1_sN
#   ctrl      default + OLLA + controller (1 % for protected)      -> b1_ctrl_sN
#   loopctrl  Phase 1 loop + OLLA + controller (needs the loop)    -> b1_loopctrl_sN  (control folder C:\ns3ctrl\b1_loopctrl_sN)
#   check     10 s run with OLLA off, to compare with a run made before the rebuild (pre_chk)
M=$1; S=${2:-4}
[ -n "$EM" ] || { echo "set EM first:  export EM=AMBULANCE_01"; exit 1; }
C0="--trajFile=traj_S7.csv --situation=S7 --tStart=90 --tEnd=200 --warmup=10 --srsPeriodicity=320 --emergencyIds=$EM --prioSched=1 --multiClass=1 --ueTxPower=23 --prbSplit=1 --diag=1"
case $M in
  a1)       R=b1_a1_s$S;       X="--olla=1" ;;
  ctrl)     R=b1_ctrl_s$S;     X="--olla=1 --laCtrl=1" ;;
  loopctrl) R=b1_loopctrl_s$S; X="--olla=1 --laCtrl=1 --ctrlDir=/mnt/c/ns3ctrl/$R"; mkdir -p /mnt/c/ns3ctrl/$R ;;
  check)    ./ns3 run --no-build "indore-nr-12cell ${C0/--tEnd=200/--tEnd=100} --RngRun=4 --outPrefix=${3:-post_chk}" > ${3:-post_chk}.log 2>&1; echo "done ${3:-post_chk}"; exit 0 ;;
  *) echo "mode: a1 | ctrl | loopctrl | check"; exit 1 ;;
esac
nohup ./ns3 run --no-build "indore-nr-12cell $C0 --RngRun=$S --outPrefix=$R $X" > $R.log 2>&1 &
echo "started $R (log $R.log)"
