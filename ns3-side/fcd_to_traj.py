#!/usr/bin/env python3
"""SUMO fcd.xml -> traj.csv (vehicle_id,time,x,y), one row per vehicle per second.
usage: python fcd_to_traj.py fcd.xml traj_S3.csv [max_vehicles]
Columns: vehicle_id,time,x,y,speed,angle,accel  (run SUMO with --fcd-output.acceleration)"""
import sys, xml.etree.ElementTree as ET
src, dst = sys.argv[1], sys.argv[2]
cap = int(sys.argv[3]) if len(sys.argv) > 3 else None
rows, ids = [], []
for _, el in ET.iterparse(src, events=("end",)):
    if el.tag == "timestep":
        t = float(el.get("time"))
        for v in el.findall("vehicle"):
            vid = v.get("id")
            if vid not in ids: ids.append(vid)
            rows.append((vid, t, float(v.get("x")), float(v.get("y")), float(v.get("speed","0")), float(v.get("angle","0")), float(v.get("acceleration","0"))))
        el.clear()
keep = set(ids[:cap]) if cap else set(ids)
with open(dst, "w") as f:
    f.write("vehicle_id,time,x,y,speed,angle,accel\n")
    for r in rows:
        if r[0] in keep: f.write(f"{r[0]},{r[1]:.2f},{r[2]:.2f},{r[3]:.2f},{r[4]:.2f},{r[5]:.2f},{r[6]:.2f}\n")
print(len(keep), "vehicles,", sum(r[0] in keep for r in rows), "rows ->", dst)
