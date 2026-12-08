"""Live Observe input for the ns-3 closed loop (used by ooda_loop.py --cl_mode ns3 --ns3_live_obs).

Builds, for every RSU/macro zone and every 5 s window, the same telemetry dict that build_observe.telemetry_input() builds
for the dataset, but from what the running simulation produces instead of stored dataset records:
  * QoS per vehicle      ns-3 req_KKKK_ue.csv of that window (loss, delay, packets; jitter/bytes/speed when ns-3 was
                         patched with patch_ctrl_live.py, otherwise documented fallbacks, see below)
  * position             ns-3 req_KKKK_ue.csv (x, y at the end of the window, i.e. build_observe's end_x/end_y)
  * mobility             the SUMO trajectory ns-3 replays (--live_traj, columns vehicle_id,time,x,y,speed):
                         mean speed and SUMO-style waiting time (time spent below 0.1 m/s since last moving) inside the window
  * vehicle class        SUMO route files (--live_routes): a vehicle is an emergency vehicle when its vType has
                         vClass emergency/authority or a type id containing 'emerg'/'ambul' (build_observe.is_emergency).
                         No vehicle name is used anywhere.
  * modelled resources   system_model.resource_state(), exactly as in the dataset
Zones, thresholds and aggregation are those of build_observe.py (nearest of config.CELL_SITES, MIN_VEHICLES_PER_ZONE,
TREND_LOOKBACK, ALERT_RADIUS_M ...), so the agents get inputs in their training distribution.
Fields the live loop cannot measure: worst_edges needs SUMO edge ids, which are only filled when --live_net (a SUMO
.net.xml, needs sumolib) is given; no downstream agent of the compact2 chain reads them."""
import csv, math, os, re, hashlib, collections
import xml.etree.ElementTree as ET
import config as C
import system_model as SM

r2 = lambda x: None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 2)
EMERG_CLASSES = {'emergency', 'authority'}
EMERG_RE = re.compile('emerg|ambul', re.I)

def _q(v, q):                                    # pandas default quantile (linear)
    v = sorted(v)
    if not v: return float('nan')
    i = (len(v) - 1) * q; lo = int(math.floor(i)); hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)

def _mean(v): return sum(v) / len(v) if v else float('nan')
def _nmean(v): return _mean([x for x in v if not math.isnan(x)])     # ignores values ns-3 could not measure

def anon_cell(zone_id, ws):
    """Per-sample pseudonym, same scheme as build_observe.anon_cell (the models never saw true cell ids)."""
    h = int(hashlib.md5(f"{C.SEED}-anon-LIVE-{zone_id}-{ws}".encode()).hexdigest()[:8], 16)
    return "R%03d" % (100 + h % 900)

def load_vehicle_classes(paths):
    """vehicle id -> is_emergency, from SUMO route files (vType vClass / type id). Vehicles not listed are regular."""
    vtype_emerg, veh_type = {}, {}
    for p in paths:
        root = ET.parse(p).getroot()
        for el in root.iter():
            tag = el.tag.split('}')[-1]
            if tag == 'vType':
                vid = el.get('id', '')
                vtype_emerg[vid] = el.get('vClass', '') in EMERG_CLASSES or bool(EMERG_RE.search(vid))
            elif tag in ('vehicle', 'trip', 'flow'):
                veh_type[el.get('id')] = el.get('type', 'DEFAULT_VEHTYPE')
    return {v: vtype_emerg.get(t, bool(EMERG_RE.search(t))) for v, t in veh_type.items()}

class Mobility:
    """Per-vehicle mean speed and SUMO-style waiting time in (ws, we], from the trajectory ns-3 replays."""
    def __init__(s, path):
        s.tr = collections.defaultdict(list)
        for r in csv.DictReader(open(path)):
            s.tr[r['vehicle_id']].append((float(r['time']), float(r['speed'])))
        s.wait = {}
        for v, pts in s.tr.items():
            pts.sort(); w = []; acc = 0.0; prev_t = None
            for t, sp in pts:
                dt = 0.0 if prev_t is None else t - prev_t
                acc = acc + dt if sp < 0.1 else 0.0
                w.append(acc); prev_t = t
            s.wait[v] = w
    def stats(s, vid, ws, we):
        pts = s.tr.get(vid)
        if not pts: return None, None
        idx = [i for i, (t, _) in enumerate(pts) if ws < t <= we + 1e-9]
        if not idx: return None, None
        return _mean([pts[i][1] for i in idx]), _mean([s.wait[vid][i] for i in idx])

class LiveObserve:
    def __init__(s, traj, routes, zone='nearest', min_vehicles=None, pkt_bytes=540, net=None, emergency_cells=False, detect='routes', approach=False):
        s.mob = Mobility(traj)
        s.emerg = load_vehicle_classes(routes) if routes else {}
        s.zone = zone; s.min_n = C.MIN_VEHICLES_PER_ZONE if min_vehicles is None else min_vehicles
        s.pkt = pkt_bytes; s.hist = collections.defaultdict(list); s.sites = C.CELL_SITES
        s.net = None
        if net:
            import sumolib                                    # optional: edge ids for worst_edges
            s.net = sumolib.net.readNet(net)
        s.n_emerg_seen = set()
        s.emergency_cells = emergency_cells          # emergency override (see window())
        s.last_emergency = set()
        s.detect = detect; s.approach = approach; s.prev_pos = {}; s.last_approach = {}

    def _edge(s, x, y):
        if s.net is None: return None
        e = s.net.getNeighboringEdges(x, y, 20.0)
        return min(e, key=lambda t: t[1])[0].getID() if e else None

    def _is_emerg(s, u):
        if s.detect == 'cam':                       # only what the network received over the radio (L3)
            if 'cam_role' not in u: raise SystemExit('req_*_ue.csv has no cam_role column: patch ns-3 with patch_emerg.py, run with --multiClass=1')
            return u['cam_role'] == 'emergency' and float(u['cam_rx'] or 0) > 0
        return s.emerg.get(u['vehicle_id'], False)

    def _approaching(s, amb_all, ws, we):
        """E2: cell each emergency vehicle is heading into one window ahead (constant velocity from its last two positions)."""
        AP = {}
        for a in amb_all:
            pp = s.prev_pos.get(a['id'])
            if pp is None or abs(pp[2] - ws) > 1e-6: continue
            dt = we - ws
            px, py = a['x'] + (a['x'] - pp[0]), a['y'] + (a['y'] - pp[1])   # position + velocity x dt
            z = min(range(len(s.sites)), key=lambda i: (px - s.sites[i][0]) ** 2 + (py - s.sites[i][1]) ** 2)
            if z != a['serving']: AP[z] = a
        s.prev_pos = {a['id']: (a['x'], a['y'], we) for a in amb_all}
        s.last_approach = {z: a['id'] for z, a in AP.items()}
        return AP

    def _approach_event(s, cars, a):
        dist = [math.hypot(c['x'] - a['x'], c['y'] - a['y']) for c in cars]
        return [{"vehicle_id": a['id'], "in_scope": False, "n_vehicles_within_300m": sum(1 for d in dist if d <= C.ALERT_RADIUS_M),
                 "nearest_vehicle_dist_m": r2(min(dist)) if dist else None, "link_loss_pct": None, "link_delay_ms": None}]

    def _vehicles(s, ues, ws, we):
        dur = we - ws; out = []
        for u in ues:
            txp = float(u['tx_packets'])
            if txp <= 0: continue
            rxp = float(u['rx_packets']); x, y = float(u['x']), float(u['y'])
            sp, wt = s.mob.stats(u['vehicle_id'], ws, we)
            if sp is None and u.get('speed_mps') not in (None, '', 'nan'): sp = float(u['speed_mps'])
            txb = float(u['tx_bytes']) if u.get('tx_bytes') not in (None, '') else txp * s.pkt      # fallback: packets x packet size
            rxb = float(u['rx_bytes']) if u.get('rx_bytes') not in (None, '') else rxp * s.pkt
            if 'mean_jitter_ms' not in u:
                raise SystemExit('req_*_ue.csv has no mean_jitter_ms column: patch the ns-3 scenario with patch_ctrl_live.py and rebuild ns-3')
            jit = float(u['mean_jitter_ms']) if u['mean_jitter_ms'] not in ('', 'nan', '-nan') else float('nan')
            v = dict(id=u['vehicle_id'], x=x, y=y, tx=txp, rx=rxp, txb=txb, rxb=rxb, loss=float(u['loss_pct']), delay=float(u['mean_delay_ms']),
                     jit=jit, thr=rxb * 8.0 / dur / 1e6, speed=sp if sp is not None else float('nan'), wait=wt if wt is not None else 0.0,
                     emerg=s._is_emerg(u), serving=int(u['cell']))
            if v['emerg']: s.n_emerg_seen.add(v['id'])
            out.append(v)
        for v in out:                                           # build_observe.add_density: others within 300 m (all active vehicles)
            v['dens'] = sum(1 for o in out if o is not v and (o['x'] - v['x']) ** 2 + (o['y'] - v['y']) ** 2 <= 300.0 ** 2)
            if s.zone == 'nearest':
                v['zone'] = min(range(len(s.sites)), key=lambda i: (v['x'] - s.sites[i][0]) ** 2 + (v['y'] - s.sites[i][1]) ** 2)
            else:
                v['zone'] = v['serving']
        return out

    def _aggregate(s, cars, dur):
        L = C.LOSS_VIOLATION_PCT
        loss = [c['loss'] for c in cars]; dly = [c['delay'] for c in cars]
        edges = collections.defaultdict(list)
        for c in cars:
            e = s._edge(c['x'], c['y'])
            if e: edges[e].append(c)
        we_ = sorted(((e, len(g), _mean([c['loss'] for c in g]), _mean([c['delay'] for c in g])) for e, g in edges.items() if len(g) >= 2),
                     key=lambda t: -t[2])[:3]
        wv = sorted(cars, key=lambda c: -c['loss'])[:3]
        return {
            "n": len(cars), "msg_rate_mean": _mean([c['tx'] / dur for c in cars]),
            "f_alert_rate": _mean([1.0 if c['tx'] / dur >= C.MSG_RATE_NOMINAL_HZ * C.ALERT_RATE_FACTOR else 0.0 for c in cars]),
            "loss_mean": _mean(loss), "loss_p95": _q(loss, .95), "delay_mean": _mean(dly), "delay_p95": _q(dly, .95),
            "jitter_mean": _nmean([c['jit'] for c in cars]), "thr_mean": _mean([c['thr'] for c in cars]),
            "delivery": sum(c['rxb'] for c in cars) / max(sum(c['txb'] for c in cars), 1),
            "dens_mean": _mean([c['dens'] for c in cars]), "dens_max": max(c['dens'] for c in cars),
            "speed_mean": _nmean([c['speed'] for c in cars]),
            "frac_stationary": _mean([1.0 if c['speed'] < C.STATIONARY_SPEED_MPS else 0.0 for c in cars]),
            "wait_mean": _mean([c['wait'] for c in cars]),
            "f_loss10": _mean([1.0 if x > L else 0.0 for x in loss]),
            "f_delay20": _mean([1.0 if x > C.DELAY_VIOLATION_MS else 0.0 for x in dly]),
            "f_delay100": _mean([1.0 if x > C.DELAY_TAIL_MS else 0.0 for x in dly]),
            "n_loss_spike": sum(1 for x in loss if x > C.LOSS_SPIKE_PCT),
            "worst_edges": [(e, n, r2(l), r2(d)) for e, n, l, d in we_],
            "worst_veh": [(c['id'], r2(c['loss']), r2(c['delay']), r2(c['speed'])) for c in wv],
        }

    def _emergency(s, cars, amb_here, amb_all):
        """build_observe.emergency_info with live distances: emergency vehicle inside the zone, or zone cars inside its alert zone."""
        if not amb_all: return []
        dist = [min(math.hypot(c['x'] - a['x'], c['y'] - a['y']) for a in amb_all) for c in cars]
        n_in = sum(1 for d in dist if d <= C.ALERT_RADIUS_M)
        if not amb_here and n_in == 0: return []
        if amb_here: ref = amb_here[0]
        else:                                                   # the emergency vehicle whose alert zone the cars are in
            ref = min(amb_all, key=lambda a: min(math.hypot(c['x'] - a['x'], c['y'] - a['y']) for c in cars))
        return [{"vehicle_id": ref['id'], "in_scope": bool(amb_here), "n_vehicles_within_300m": n_in,
                 "nearest_vehicle_dist_m": r2(min(dist)) if dist else None,
                 "link_loss_pct": r2(_mean([a['loss'] for a in amb_here])) if amb_here else None,
                 "link_delay_ms": r2(_mean([a['delay'] for a in amb_here])) if amb_here else None}]

    def window(s, ues, ws, we):
        """All zone inputs of one window: {zone_index: telemetry dict}, only zones with >= min_vehicles regular vehicles
        (MIN_VEHICLES_PER_ZONE, as in the dataset). Also returns the per-zone vehicle counts for logging."""
        dur = we - ws; V = s._vehicles(ues, ws, we)
        amb_all = [v for v in V if v['emerg']]
        out, counts = {}, {}
        # emergency override: the cells that SERVE an emergency vehicle or a vehicle inside its alert zone (ns-3 serving cell)
        # are always decided, with their own served vehicles and no minimum of 3 (at least 1 regular vehicle is needed for statistics)
        E = set()
        if s.emergency_cells and amb_all:
            R2 = C.ALERT_RADIUS_M ** 2
            E = {a['serving'] for a in amb_all} | {v['serving'] for v in V if not v['emerg'] and any((v['x'] - a['x']) ** 2 + (v['y'] - a['y']) ** 2 <= R2 for a in amb_all)}
        AP = s._approaching(amb_all, ws, we) if (s.approach and s.emergency_cells) else {}
        E |= set(AP)
        s.last_emergency = E
        for z in range(len(s.sites)):
            if z in E:
                cars = [v for v in V if v['serving'] == z and not v['emerg']]; amb = [v for v in V if v['serving'] == z and v['emerg']]
                counts[z] = len(cars)
                if not cars: continue
            else:
                cars = [v for v in V if v['zone'] == z and not v['emerg']]; amb = [v for v in V if v['zone'] == z and v['emerg']]
                counts[z] = len(cars)
                if not cars or len(cars) < s.min_n: continue
            a = s._aggregate(cars, dur); emerg = s._emergency(cars, amb, amb_all)
            if not emerg and z in AP: emerg = s._approach_event(cars, AP[z])     # E2: emergency vehicle arriving next window
            H = s.hist[z]; prev = None
            if H:
                last = H[-C.TREND_LOOKBACK:]
                prev = {"loss_mean": _mean([h['loss_mean'] for h in last]), "n": _mean([h['n'] for h in last])}
            H.append(a)
            label = anon_cell(z, int(ws))
            out[z] = {
                "window_s": [float(ws), float(we)], "scope": {"type": "cell", "cell_id": label},
                "n_active_vehicles": a["n"],
                "loss_pct": {"mean": r2(a["loss_mean"]), "p95": r2(a["loss_p95"])},
                "delay_ms": {"mean": r2(a["delay_mean"]), "p95": r2(a["delay_p95"])},
                "jitter_ms_mean": r2(a["jitter_mean"]), "throughput_mbps_mean": r2(a["thr_mean"]),
                "delivery_ratio": r2(a["delivery"]),
                "v2x_messages": {"mean_rate_hz": r2(a["msg_rate_mean"]), "frac_alert_rate": r2(a["f_alert_rate"])},
                "resource_state": SM.resource_state({"n_active_vehicles": a["n"], "special_events": emerg}),
                "density_300m": {"mean": r2(a["dens_mean"]), "max": r2(a["dens_max"])},
                "speed_mps_mean": r2(a["speed_mean"]), "frac_speed_lt_0.5": r2(a["frac_stationary"]),
                "waiting_s_mean": r2(a["wait_mean"]),
                "frac_loss_gt_10pct": r2(a["f_loss10"]), "frac_delay_gt_thr": r2(a["f_delay20"]),
                "frac_delay_gt_100ms": r2(a["f_delay100"]), "n_loss_gt_50pct": a["n_loss_spike"],
                "worst_edges": [{"edge": e, "n": n, "loss_pct": l, "delay_ms": d} for e, n, l, d in a["worst_edges"]],
                "worst_vehicles": [{"id": v, "loss_pct": l, "delay_ms": d, "speed_mps": sp} for v, l, d, sp in a["worst_veh"]],
                "prev_windows_mean": ({"loss_pct": r2(prev["loss_mean"]), "n_vehicles": r2(prev["n"])} if prev else None),
                "emergency_vehicles": emerg,
            }
        return out, counts
