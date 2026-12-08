# Decide v3: the handover offset as Decide's 13th digit (teacher v2, offset field)

Unzip into C:\Users\HP\Desktop\C-V2X-OODA(0.2 SEC)\ . Run the commands from ...\Fine-tune unless stated.

Files
- OODA\compact3.py       v3 code: Decide input = v2 input + "ho=site,veh,dveh,q,hol,loss,nb,off"; output = 12 v2 digits + 1 offset level (0,1,2,3 = 0,-3,-6,-9 dB). v2 is untouched.
- OODA_ho\ho_rows.csv    5,964 D50 site-windows from the exploration runs, with the DRL agent's offset label (computed from the same rounded values the model sees; 0 conflicts;
                         the agent leaves 0 dB only if its predicted gain is >= 0.01: 498 rows at -9 dB, 488 of them at site 0).
                         Held-out runs for the check: exp s15, exp2 s21 and s27, exp3 s43 (996 rows).
- OODA\build_decide3.py  builds the v3 Decide data from the data decide_cov2 was trained on.
- OODA\check_ho.py       agreement check on the held-out rows (pass: offset digit = teacher on >= 95 %).
- OODA\patch_ho_loop.py  adds --decide_ho to ooda_loop.py / ns3_bridge.py (the bridge writes cio_KKKK.csv from Decide's offsets).

1) Data (seconds)
.\ft\Scripts\python.exe ..\OODA\build_decide3.py --base ..\OODA_dcov2\data_compact2_dcov --ho ..\OODA_ho\ho_rows.csv --out ..\OODA_ho\data_compact3

2) Fine-tune Decide, warm start from decide_cov2 (time unknown: note the time of the first 200 steps and tell Claude before letting it run on)
.\ft\Scripts\python.exe train_lora.py --agent decide --model meta-llama/Llama-3.2-3B-Instruct --data_dir ..\OODA_ho\data_compact3 --init_adapter adapters\decide_cov2 --out adapters\decide_ho --max_steps 1000 --eval_steps 200 --save_steps 200 --eval_max 200 --save_only_model
(If adapters\decide_ho has no adapter_model.safetensors at its top level, copy the contents of its last checkpoint-* folder up one level.)

3) Merge, convert, quantise (as README_INFER step 4)
.\ft\Scripts\python.exe ..\OODA\export_merged.py --adapter adapters\decide_ho --out merged\decide_ho
.\ft\Scripts\python.exe C:\llama.cpp\src\convert_hf_to_gguf.py merged\decide_ho --outfile gguf\decide_ho-f16.gguf --outtype f16
C:\llama.cpp\llama-quantize.exe gguf\decide_ho-f16.gguf gguf\decide_ho-Q4_K_M.gguf Q4_K_M

4) Agreement check (stop the old Decide server on 8082 first)
C:\llama.cpp\llama-server.exe -m gguf\decide_ho-Q4_K_M.gguf -ngl 99 -c 1024 --port 8082
.\ft\Scripts\python.exe ..\OODA\check_ho.py --data_dir ..\OODA_ho\data_compact3 --url http://127.0.0.1:8082

5) Loop patch (inside ..\OODA):  python patch_ho_loop.py

6) Live run = the 3 Dec offset-loop command with --ns3_cio replaced by --decide_ho (servers: orient 8081, decide_ho 8082, act 8083):
$env:OODA_CODEBOOK = (Resolve-Path ..\OODA_dcov2\codebook2d.json)
$ho = @('..\OODA\ooda_loop.py','--schema_dir','..\OODA\schemas','--n','0','--compact2','--observe_mode','rules','--act_mode','llm','--engine','llama','--llama_urls','orient=http://127.0.0.1:8081,decide=http://127.0.0.1:8082,act=http://127.0.0.1:8083','--cl_mode','ns3','--ns3_live_obs','--live_zone','serving','--live_min_vehicles','1','--live_detect','cam','--live_approach','--live_traj','C:\ns3ctrl\traj_D50.csv','--live_routes','C:\ns3ctrl\ambulance_S7.rou.xml','--ns3_power_map','none','--decide_ho')
   ns-3 (WSL): the 3 Dec loop command plus --obsAll=1, i.e.  --ctrlDir=/mnt/c/ns3ctrl/<run> --cioCtrl=1 --obsAll=1
   (--obsAll=1 is required: the site-loss input is built from the all-vehicle req_KKKK_ue.csv, as in exploration.)
