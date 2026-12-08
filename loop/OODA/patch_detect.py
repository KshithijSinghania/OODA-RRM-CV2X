#!/usr/bin/env python3
"""Emergency detection over the radio (L3) and advance warning to the next cell (E2):  python patch_detect.py
(run in the OODA folder, AFTER patch_live_obs.py, patch_emergency.py ... patch_hold.py)

--live_detect cam   a vehicle counts as an emergency vehicle in a window only if the network RECEIVED at least one of its
                    uplink status messages in that window declaring role 'emergency' (req_*_ue.csv columns cam_rx,
                    cam_role, written by ns-3 patched with patch_emerg.py and run with --multiClass=1). The SUMO route
                    files are not used for this, so a lost or late message means a missed or late detection.
                    Default --live_detect routes = the old behaviour (vehicle class from the route files).
--live_approach     E2: for every detected emergency vehicle, its velocity over the last window (from its positions at
                    the end of the previous and the current window) predicts where it will be one window ahead; if the
                    nearest site to that point is not its serving cell, that cell is decided this window too (with at
                    least 1 served vehicle) and gets the emergency event (in_scope false), so it can prepare before the
                    vehicle arrives. Uses only current and past positions; no route knowledge. Needs the emergency
                    override (--ns3_emergency, on with --ns3_policy).
Writes .bak_detect copies first; refuses to run twice."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'live_detect' in s or '_approach_event' in s: sys.exit(f'{path}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_detect'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

patch('live_observe.py', [
("    def __init__(s, traj, routes, zone='nearest', min_vehicles=None, pkt_bytes=540, net=None, emergency_cells=False):\n",
 "    def __init__(s, traj, routes, zone='nearest', min_vehicles=None, pkt_bytes=540, net=None, emergency_cells=False, detect='routes', approach=False):\n"),
("        s.last_emergency = set()\n",
 "        s.last_emergency = set()\n"
 "        s.detect = detect; s.approach = approach; s.prev_pos = {}; s.last_approach = {}\n"),
("    def _vehicles(s, ues, ws, we):\n",
 "    def _is_emerg(s, u):\n"
 "        if s.detect == 'cam':                       # only what the network received over the radio (L3)\n"
 "            if 'cam_role' not in u: raise SystemExit('req_*_ue.csv has no cam_role column: patch ns-3 with patch_emerg.py, run with --multiClass=1')\n"
 "            return u['cam_role'] == 'emergency' and float(u['cam_rx'] or 0) > 0\n"
 "        return s.emerg.get(u['vehicle_id'], False)\n\n"
 "    def _approaching(s, amb_all, ws, we):\n"
 "        \"\"\"E2: cell each emergency vehicle is heading into one window ahead (constant velocity from its last two positions).\"\"\"\n"
 "        AP = {}\n"
 "        for a in amb_all:\n"
 "            pp = s.prev_pos.get(a['id'])\n"
 "            if pp is None or abs(pp[2] - ws) > 1e-6: continue\n"
 "            dt = we - ws\n"
 "            px, py = a['x'] + (a['x'] - pp[0]), a['y'] + (a['y'] - pp[1])   # position + velocity x dt\n"
 "            z = min(range(len(s.sites)), key=lambda i: (px - s.sites[i][0]) ** 2 + (py - s.sites[i][1]) ** 2)\n"
 "            if z != a['serving']: AP[z] = a\n"
 "        s.prev_pos = {a['id']: (a['x'], a['y'], we) for a in amb_all}\n"
 "        s.last_approach = {z: a['id'] for z, a in AP.items()}\n"
 "        return AP\n\n"
 "    def _approach_event(s, cars, a):\n"
 "        dist = [math.hypot(c['x'] - a['x'], c['y'] - a['y']) for c in cars]\n"
 "        return [{\"vehicle_id\": a['id'], \"in_scope\": False, \"n_vehicles_within_300m\": sum(1 for d in dist if d <= C.ALERT_RADIUS_M),\n"
 "                 \"nearest_vehicle_dist_m\": r2(min(dist)) if dist else None, \"link_loss_pct\": None, \"link_delay_ms\": None}]\n\n"
 "    def _vehicles(s, ues, ws, we):\n"),
("                     emerg=s.emerg.get(u['vehicle_id'], False), serving=int(u['cell']))\n",
 "                     emerg=s._is_emerg(u), serving=int(u['cell']))\n"),
("        s.last_emergency = E\n",
 "        AP = s._approaching(amb_all, ws, we) if (s.approach and s.emergency_cells) else {}\n"
 "        E |= set(AP)\n"
 "        s.last_emergency = E\n"),
("            a = s._aggregate(cars, dur); emerg = s._emergency(cars, amb, amb_all)\n",
 "            a = s._aggregate(cars, dur); emerg = s._emergency(cars, amb, amb_all)\n"
 "            if not emerg and z in AP: emerg = s._approach_event(cars, AP[z])     # E2: emergency vehicle arriving next window\n"),
])

patch('ooda_loop.py', [
("ap.add_argument('--live_zone',",
 "ap.add_argument('--live_detect', default='routes', choices=['routes', 'cam'], help='emergency vehicles from the SUMO route files (routes) or only from received uplink status messages (cam; ns-3 patch_emerg.py + --multiClass=1)')\n"
 "ap.add_argument('--live_approach', action='store_true', help='E2: also decide the cell an emergency vehicle is heading into, one window ahead (from its last two positions)')\n"
 "ap.add_argument('--live_zone',"),
("emergency_cells=a.ns3_emergency)",
 "emergency_cells=a.ns3_emergency, detect=a.live_detect, approach=a.live_approach)"),
])
print('done: --live_detect cam (ns-3: patch_emerg.py, --multiClass=1) and --live_approach')
