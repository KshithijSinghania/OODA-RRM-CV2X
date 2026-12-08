r"""Live OODA <-> ns-3 bridge (used by ooda_loop.py --cl_mode ns3; put this file next to ooda_loop.py).
Each 5 s window ns-3 (patched with patch_ctrl_loop.py, run with --ctrlDir=DIR) writes DIR/req_KKKK_{cell,ue}.csv + .ready and waits.
For every (window, cell) chain ooda_loop runs:
  begin(go)        wait for ns-3's measurement of that window; overwrite the QoS fields of the Observe INPUT telemetry with the
                   MEASURED ns-3 values of the vehicles served by that cell (mobility/SUMO fields stay as in the dataset: same trajectories)
  Observe(rules) -> Orient(LLM) -> Decide(LLM) -> Act(LLM, no feedback: its training feedback is next-window, i.e. future)
  set_policy(pol)  policy -> that cell's TxPower (same mapping as policy_to_schedule.py), sent to ns-3 when the window is complete;
                   it governs the NEXT window (causal).
Optional --ns3_correct: a global correction (block hill-climbing on measured network loss) added on top of the OODA powers (OODA + feedback).
Optional --ns3_rule rsrp_teacher.json (+ --ns3_rule_mode protect|rule): the RSRP rule (fit_rsrp_teacher.py; each cell's depth from the 10th-percentile
RSRP of its vehicles) sets every cell's power offset. 'rule' = the rule alone (OODA decisions ignored; reproduces the standalone rule runs);
'protect' = the same, except that where the Orient agent tags the cell's situation as anything but 'baseline' (emergency, dense intersection, ...) the cell
never cuts deeper than the OODA policy's own power (offset = max(rule, OODA)): the LLM chain decides WHERE to protect, the rule decides HOW DEEP.
Optional --ns3_enforcer (ns3_enforcer.py): the trained DRL enforcer runs per decided cell on its analytic cell model; its power residual vs the OODA policy
(policy-follow) is added to the offset above. Only the enforcer's POWER is transferred; its PRB shares have nothing to act on in this ns-3 setup."""
import os, re, csv, json, math, time
import config as C
import compact3 as C3                                   # patch_ho_loop.py

def _pct(v, q):
    v = sorted(v); i = (len(v) - 1) * q; lo = int(math.floor(i)); hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)

def _sev(f):
    for hi, name in C.SEVERITY_BINS:
        if f < hi: return name
    return C.SEVERITY_BINS[-1][1]

class _Hill:
    def __init__(s, start, step, min_step, block, lo, hi):
        s.off, s.dir, s.step, s.min_step, s.block, s.lo, s.hi = start, -1.0, step, min_step, block, lo, hi
        s.prev, s.acc, s.rev = None, [0.0, 0.0, 0], 0
    def update(s, tx, lost):
        s.acc[0] += tx; s.acc[1] += lost; s.acc[2] += 1
        if s.acc[2] < s.block: return
        L = s.acc[1] / s.acc[0] if s.acc[0] else 0.0; s.acc = [0.0, 0.0, 0]
        if s.prev is not None and L > s.prev:
            s.dir = -s.dir; s.rev += 1
            if s.rev % 2 == 0: s.step = max(s.min_step, s.step / 2)
        s.prev = L; s.off = min(s.hi, max(s.lo, s.off + s.dir * s.step))

class _Rule:
    """RSRP rule (same logic as ctrl_server.py --policy rsrp): per cell, 10th-percentile RSRP of its served vehicles normalised to default power
    -> offset from the table; a new target must persist `persist` windows before it is applied."""
    def __init__(s, path, persist):
        s.T = json.load(open(path)); s.persist = persist; s.off = {}; s.pend = {}
    def update(s, ues, sites, applied):
        for site in sites:
            o_now = s.off.get(site, 0.0); a_now = applied.get(site, 0.0); rs = []
            for u in ues:
                if int(u['cell']) != site or float(u['tx_packets']) <= 0: continue
                v = u['rsrp_dbm']
                if v in ('', 'nan', '-nan'): continue
                v = float(v)
                if math.isfinite(v): rs.append(v - a_now)
            if not rs: continue
            x = _pct(rs, 0.10) if len(rs) >= s.T['min_ues'] else sum(rs) / len(rs)
            tgt = s.T['offsets'][sum(x > e for e in s.T['edges'])]
            if tgt == o_now: s.pend.pop(site, None); continue
            pt, n = s.pend.get(site, (None, 0)); n = n + 1 if pt == tgt else 1; s.pend[site] = (tgt, n)
            if n >= s.persist: s.off[site] = tgt; s.pend.pop(site, None)


class _Cio:
    """Handover cell offsets per site from the measured load (patch_cio_loop.py). Values fixed 2026-12-03."""
    Q_HI, Q_LO, STEP, MIN, CALM = 8192.0, 2048.0, 3.0, -9.0, 2
    def __init__(s, D):
        s.off, s.calm = {}, {}
        s.log = open(os.path.join(D, 'cio_log.csv'), 'a'); s.log.write('k,site,vehicles,embb_q_bytes,urllc_hol_ms_max,tag,cio_db\n'); s.log.flush()
    def update(s, k, load, tags):
        for site in sorted(load):
            r = load[site]; q = float(r['embb_q_bytes']); o = s.off.get(site, 0.0); t = tags.get(site)
            if t == 'emergency_preempt': pass                                  # OODA gate: keep the offset during an emergency
            elif q > s.Q_HI: o = max(s.MIN, o - s.STEP); s.calm[site] = 0
            elif q < s.Q_LO:
                s.calm[site] = s.calm.get(site, 0) + 1
                if s.calm[site] >= s.CALM and o < 0: o = min(0.0, o + s.STEP); s.calm[site] = 0
            else: s.calm[site] = 0
            s.off[site] = o
            s.log.write(f"{k},{site},{r.get('vehicles', '')},{q:.1f},{r.get('urllc_hol_ms_max', '')},{t or ''},{o:.1f}\n")
        s.log.flush()

class NS3Loop:
    def __init__(s, a):
        s.D = a.ns3_dir; s.tstart = a.ns3_tstart; s.t1 = a.ns3_t1; s.base = (a.ns3_txMacro, a.ns3_txRsu)
        s.full = a.ns3_full_dbm; s.timeout = a.ns3_timeout; s.delay_thr = a.ns3_delay_thr if a.ns3_delay_thr is not None else getattr(C, 'DELAY_VIOLATION_MS', 30.0)
        s.hill = _Hill(0.0, 3.0, 1.0, 2, -6.0, 13.0) if a.ns3_correct else None
        s.next_k = 0; s.cur_k = None; s.site = None; s.pending = {}; s.last_delta = {}; s.prev = {}; s.cache = {}; s.cur_pol_id = None
        s.rule = _Rule(a.ns3_rule, getattr(a, 'ns3_persist', 2)) if getattr(a, 'ns3_rule', None) else None
        s.emergency = getattr(a, 'ns3_emergency', False)
        s.policy_mode = getattr(a, 'ns3_policy', False)
        s.ppol, s.attempt, s.act_pol, s.backoff = {}, {}, {}, {}
        s.uepow_on = getattr(a, 'ns3_uepow', False); s.ppow, s.uepow = {}, {}
        s.prb_on = getattr(a, 'ns3_prb', False); s.pprb, s.prb = {}, {}
        s.pmap = getattr(a, 'ns3_power_map', 'budget') or 'budget'
        s.fast_on = getattr(a, 'ns3_fast', False); s.pfw, s.fw = {}, {}
        s.hold = getattr(a, 'ns3_hold', 1); s.hold = 1 if s.hold is None else s.hold; s.last_k = {}
        s.nb_m = 600.0                                  # 'neighbouring site' = any other site within this distance
        if s.policy_mode:
            s.plog = open(os.path.join(s.D, 'policy_log.csv'), 'a'); s.plog.write('k,prio_sites,backoff_db_by_site\n')
        s.rule_mode = getattr(a, 'ns3_rule_mode', 'protect'); s.applied = {}; s.last_tag = {}; s.ptag = {}
        s.cio = _Cio(s.D) if getattr(a, 'ns3_cio', False) else None          # patch_cio_loop.py
        s.ho_on = getattr(a, 'decide_ho', False); s.pcio, s.ho_off, s.ho_last, s.ho_feat, s.ho_cur = {}, {}, {}, {}, None   # patch_ho_loop.py
        if s.ho_on:
            os.makedirs(s.D, exist_ok=True)
            s.ho_log = open(os.path.join(s.D, 'ho_log.csv'), 'a'); s.ho_log.write('k,site,ho,llm_db,applied_db,guard\n'); s.ho_log.flush()
        s.enf = None; s.gobs = {}; s.enf_pend = {}; s.enf_res = {}; s.enf_err = 0
        if getattr(a, 'ns3_enforcer', False):
            import ns3_enforcer
            s.enf = ns3_enforcer.NS3Enforcer(a.cl_enforcer_dir, a.cl_runs or os.path.join(a.cl_enforcer_dir, 'runs'), kind=a.cl_enforcer, agent_seed=a.cl_agent_seed,
                                             log_path=os.path.join(s.D, 'enforcer_log.csv'))
        os.makedirs(s.D, exist_ok=True)
        s.log = open(os.path.join(s.D, 'ooda_ctrl_log.csv'), 'a')
        s.log.write('k,t_end,warmup,net_tx,net_lost,net_loss_pct,n_cells_decided,correction_db,rule_mean_offset_db,n_cells_protected,enf_mean_residual_db\n'); s.log.flush()
    # ---------- ordering
    @staticmethod
    def _w0(go): return float(json.loads(go['messages'][1]['content'])['window_s'][0])
    @staticmethod
    def _site(go):
        m = re.search(r'(\d+)\s*$', str(go.get('cell') or json.loads(go['messages'][1]['content'])['scope']['cell_id']))
        return int(m.group(1))
    def group(s, chains):
        sel = [c for c in chains if s.tstart <= s._w0(c[0]) < s.t1]
        if s.enf:                                             # dataset telemetry of every window: the enforcer's world demand for the window a policy will govern
            for c in sel:
                try: s.gobs[(s._site(c[0]), int(round((s._w0(c[0]) - s.tstart) / 5.0)))] = json.loads(c[0]['messages'][2]['content'])
                except Exception: pass
        sel.sort(key=lambda c: (s._w0(c[0]), s._site(c[0])))
        s.eps = sorted({s._w0(c[0]) for c in sel}); s.W = 1
        return sel
    # ---------- ns-3 files
    def _wait(s, k):
        if k in s.cache: return s.cache[k]
        rdy = os.path.join(s.D, f'req_{k:04d}.ready'); t0 = time.time()
        while not os.path.exists(rdy):
            if os.path.exists(os.path.join(s.D, 'end.flag')): raise SystemExit(f'ns-3 ended before window {k}')
            if time.time() - t0 > s.timeout: raise SystemExit(f'timeout waiting for {rdy} (did ns-3 crash?)')
            time.sleep(0.2)
        cells = {int(r['cell']): r for r in csv.DictReader(open(os.path.join(s.D, f'req_{k:04d}_cell.csv')))}
        ues = list(csv.DictReader(open(os.path.join(s.D, f'req_{k:04d}_ue.csv'))))
        s.cache[k] = (cells, ues); return s.cache[k]
    def _respond(s, k):
        cells, _ = s._wait(k)
        for site in s.pending.get(k, {}): s.last_k[site] = k     # valid decision in window k
        for site in list(s.last_k):                             # no valid decision for more than s.hold windows: back to default
            if k - s.last_k[site] > s.hold:
                s.last_k.pop(site); s.last_delta.pop(site, None); s.enf_res.pop(site, None)
                s.prb.pop(site, None); s.uepow.pop(site, None); s.fw.pop(site, None); s.pfw.get(k, {}).pop(site, None); s.pprb.get(k, {}).pop(site, None); s.ppow.get(k, {}).pop(site, None)
        new_tags = s.ptag.get(k, {})
        if s.emergency:                                    # fresh tags: a site not decided in window k loses its Emergency/Busy tag
            for site in list(s.last_tag):
                if site not in new_tags: s.last_tag.pop(site)
            prio = sorted(site for site, t in new_tags.items() if t == 'emergency_preempt')
        if s.policy_mode:                                  # the policy's own pre-emption and interference coordination
            fresh = s.ppol.pop(k, {}); att = s.attempt.pop(k, set())
            act = dict(fresh)
            for site in att - set(fresh):                  # chain failed: keep this site's previous actions one more window
                if site in s.act_pol: act[site] = s.act_pol[site]
            s.act_pol = act
            prio = sorted(site for site, (pe, st) in act.items() if pe)
            s.backoff = {}
            for site, (pe, st) in act.items():
                f_ = C.OPT['strategy'].get(st, (1.0,))[0]
                db = 10 * math.log10(f_) if f_ > 0 else 0.0
                if db >= 0: continue
                x0, y0 = C.CELL_SITES[site]
                for o, (x1, y1) in enumerate(C.CELL_SITES):
                    if o != site and o not in prio and math.hypot(x1 - x0, y1 - y0) <= s.nb_m: s.backoff[o] = min(s.backoff.get(o, 0.0), db)
            s.plog.write(f"{k},{' '.join(map(str, prio))},{' '.join(f'{o}:{v:.2f}' for o, v in sorted(s.backoff.items()))}\n"); s.plog.flush()
            if s.fast_on:                                  # class weights for the per-tick fast layer
                s.fw.update(s.pfw.pop(k, {}))
                tmpf = os.path.join(s.D, f'fast_{k:04d}.tmp')
                with open(tmpf, 'w') as f: f.write('site,w_urllc,w_embb\n' + ''.join(f'{x},{u:.3f},{e:.3f}\n' for x, (u, e) in sorted(s.fw.items())))
                os.replace(tmpf, os.path.join(s.D, f'fast_{k:04d}.csv'))
            if s.prb_on:                                   # per-class resource split = the policy's prb_priority, last valid value per site
                s.prb.update(s.pprb.pop(k, {}))
                tmpr = os.path.join(s.D, f'prb_{k:04d}.tmp')
                with open(tmpr, 'w') as f: f.write('site,urllc_pct,embb_pct,mmtc_pct,first\n' + ''.join(f'{x},{u},{e},{m},{fi}\n' for x, (u, e, m, fi) in sorted(s.prb.items())))
                os.replace(tmpr, os.path.join(s.D, f'prb_{k:04d}.csv'))
            if s.uepow_on:                                 # vehicle power = the policy's URLLC budget, last valid value per site
                s.uepow.update(s.ppow.pop(k, {}))
                tmpu = os.path.join(s.D, f'uepow_{k:04d}.tmp')
                with open(tmpu, 'w') as f: f.write('site,dbm\n' + ''.join(f'{x},{v:.2f}\n' for x, v in sorted(s.uepow.items())))
                os.replace(tmpu, os.path.join(s.D, f'uepow_{k:04d}.csv'))
        if s.emergency:
            tmpp = os.path.join(s.D, f'prio_{k:04d}.tmp')
            with open(tmpp, 'w') as f: f.write('site\n' + ''.join(f'{x}\n' for x in prio))
            os.replace(tmpp, os.path.join(s.D, f'prio_{k:04d}.csv'))          # written BEFORE resp_k, which ns-3 waits for
        if s.cio:                                          # patch_cio_loop.py: handover offsets for the next window, BEFORE resp_k
            lp = os.path.join(s.D, f'req_{k:04d}_load.csv')
            if os.path.exists(lp):
                load = {int(r['site']): r for r in csv.DictReader(open(lp))}
                tags = dict(s.last_tag); tags.update(s.ptag.get(k, {}))
                s.cio.update(k, load, tags)
                tmpc = os.path.join(s.D, f'cio_{k:04d}.tmp')
                with open(tmpc, 'w') as f: f.write('site,cio_db\n' + ''.join(f'{x},{v:.1f}\n' for x, v in sorted(s.cio.off.items())))
                os.replace(tmpc, os.path.join(s.D, f'cio_{k:04d}.csv'))
        if s.ho_on:                                        # patch_ho_loop.py: offsets for the next window from Decide's 13th digit, BEFORE resp_k
            for site, v in s.pcio.pop(k, {}).items(): s.ho_off[site] = v; s.ho_last[site] = k
            for site in list(s.ho_last):                   # no valid decision for more than s.hold windows: back to 0 dB
                if k - s.ho_last[site] > s.hold: s.ho_last.pop(site); s.ho_off.pop(site, None)
            tmpc = os.path.join(s.D, f'cio_{k:04d}.tmp')
            with open(tmpc, 'w') as f: f.write('site,cio_db\n' + ''.join(f'{x},{float(s.ho_off.get(x, 0.0)):.1f}\n' for x in range(len(C.CELL_SITES))))
            os.replace(tmpc, os.path.join(s.D, f'cio_{k:04d}.csv'))
        for site, d in s.pending.pop(k, {}).items(): s.last_delta[site] = d
        for site, t in s.ptag.pop(k, {}).items(): s.last_tag[site] = t
        for site, r_ in s.enf_pend.pop(k, {}).items(): s.enf_res[site] = r_
        if s.rule: s.rule.update(s._wait(k)[1], sorted(cells), s.applied)       # measured window k, normalised by the offset that was in force
        r0 = next(iter(cells.values())); warm = r0['warmup'] == '1'
        tx = sum(float(r['tx_packets']) for r in cells.values()); lost = sum(max(0.0, float(r['tx_packets']) - float(r['rx_packets'])) for r in cells.values())
        if s.hill and not warm: s.hill.update(tx, lost)
        corr = s.hill.off if s.hill else 0.0
        tmp = os.path.join(s.D, f'resp_{k:04d}.tmp')
        with open(tmp, 'w') as f:
            f.write('site,tx_dbm\n')
            nprot = 0
            for site in sorted(cells):
                b = s.base[0] if site == 0 else s.base[1]; d = s.last_delta.get(site, 0.0)
                if s.rule:
                    r = s.rule.off.get(site, 0.0)
                    prot = s.rule_mode == 'protect' and site in s.last_delta and s.last_tag.get(site) not in (None, 'baseline')
                    off = max(r, d) if prot else r; nprot += bool(prot)
                else: off = d
                off += s.enf_res.get(site, 0.0) if site in s.last_delta else 0.0       # DRL enforcer residual (0 without --ns3_enforcer)
                if s.policy_mode: off += s.backoff.get(site, 0.0)                     # neighbours' interference coordination
                tx_site = min(b, max(b - 18.0, b + off + corr)); s.applied[site] = tx_site - b
                f.write(f'{site},{tx_site:.4f}\n')
        os.replace(tmp, os.path.join(s.D, f'resp_{k:04d}.csv'))
        s.log.write(f"{k},{r0['t_end']},{int(warm)},{tx:.0f},{lost:.0f},{100*lost/tx if tx else 0:.4f},{len(s.last_delta)},{corr:.3f},{(sum(s.rule.off.values()) / max(1, len(cells))) if s.rule else float('nan'):.3f},{nprot if s.rule else 0},{(sum(s.enf_res.get(x_, 0.0) for x_ in s.last_delta) / max(1, len(s.last_delta))) if s.enf else float('nan'):.3f}\n"); s.log.flush()
        s.next_k = k + 1
    # ---------- hooks called by ooda_loop
    def begin(s, go):
        k = int(round((s._w0(go) - s.tstart) / 5.0)); site = s._site(go)
        while s.next_k < k: s._respond(s.next_k)              # close earlier windows (also ones with no chain)
        cells, ues = s._wait(k); s.cur_k, s.site = k, site
        s.attempt.setdefault(k, set()).add(site)
        if go.get('live'): return {'k': k, 'site': site, 'live': True}        # LIVE Observe: the input already IS the live measurement
        inp = json.loads(go['messages'][1]['content'])
        mine = [u for u in ues if int(u['cell']) == site and float(u['tx_packets']) > 0]
        if mine:
            loss = [float(u['loss_pct']) for u in mine]; dly = [float(u['mean_delay_ms']) for u in mine]
            txs = sum(float(u['tx_packets']) for u in mine); rxs = sum(float(u['rx_packets']) for u in mine)
            n = len(mine); lm = sum(loss) / n
            inp['loss_pct'] = dict(inp.get('loss_pct') or {}, mean=round(lm, 3), p95=round(_pct(loss, 0.95), 3))
            inp['delay_ms'] = dict(inp.get('delay_ms') or {}, mean=round(sum(dly) / n, 3))
            inp['frac_loss_gt_10pct'] = round(sum(x > 10 for x in loss) / n, 4)
            inp['frac_delay_gt_thr'] = round(sum(x > s.delay_thr for x in dly) / n, 4)
            inp['frac_delay_gt_100ms'] = round(sum(x > 100 for x in dly) / n, 4)
            inp['n_loss_gt_50pct'] = int(sum(x > 50 for x in loss))
            inp['delivery_ratio'] = round(rxs / txs, 5) if txs else 1.0
            c = cells.get(site)
            if c and float(c['ues']) > 0: inp['throughput_mbps_mean'] = round(float(c['thr_mbps']) / float(c['ues']), 4)
            inp['worst_vehicles'] = [{'id': u['vehicle_id'], 'loss_pct': float(u['loss_pct'])} for u in sorted(mine, key=lambda u: -float(u['loss_pct']))[:3]]
            if site in s.prev: inp['prev_windows_mean'] = s.prev[site]
            s.prev[site] = {'loss_pct': lm, 'n_vehicles': inp.get('n_active_vehicles', n)}
        go['messages'][1]['content'] = json.dumps(inp)
        return {'k': k, 'site': site, 'measured_vehicles': len(mine)}
    # ---------- LIVE Observe (ooda_loop --ns3_live_obs)
    def live_chains(s, LO, env):
        """Generator of (observe, orient, decide, act) environment records built from ns-3 + SUMO, window by window.
        Closes window k-1 (writes resp) before waiting for req_k, exactly like begin() does."""
        J = lambda x: json.dumps(x, separators=(',', ':'))
        nW = int(round((s.t1 - s.tstart) / 5.0)); s.eps = list(range(nW)); s.W = 1
        lg = open(os.path.join(s.D, 'live_obs_log.csv'), 'a'); lg.write('k,t_start,zone,n_regular,decided,emergency\n')
        for k in range(nW):
            while s.next_k < k: s._respond(s.next_k)
            cells, ues = s._wait(k); r0 = next(iter(cells.values())); ws, we = float(r0['t_start']), float(r0['t_end'])
            inputs, counts = LO.window(ues, ws, we)
            for z in sorted(counts): lg.write(f"{k},{ws},{z},{counts[z]},{int(z in inputs)},{int(bool(inputs.get(z, {}).get('emergency_vehicles')))}\n")
            lg.flush()
            for z in sorted(inputs):
                pid = 'P-' + __import__('hashlib').md5(f'live-{s.D}-{k}-{z}'.encode()).hexdigest()[:8]
                go = {'id': f'LIVE-cell-C{z:02d}-{int(ws)}', 'situation': 'LIVE', 'cell': f'C{z:02d}', 'live': True, 'k': k, 'site': z, 'pid': pid,
                      'n_regular': counts[z], 'messages': [{'role': 'system', 'content': C.OBSERVE_SYSTEM_PROMPT}, {'role': 'user', 'content': J(inputs[z])}, {'role': 'assistant', 'content': 'null'}]}
                g1 = {'messages': [{'role': 'system', 'content': C.ORIENT_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'intent_registry': env, 'retrieved_snippets': []})}, {'role': 'assistant', 'content': 'null'}]}
                g2 = {'messages': [{'role': 'system', 'content': C.DECIDE_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'system_model': C.SYSTEM_MODEL})}, {'role': 'assistant', 'content': 'null'}]}
                g3 = {'messages': [{'role': 'system', 'content': C.ACT_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'constraints': {'max_vehicle_power_dbm': C.SYSTEM_MODEL['max_vehicle_power_dbm']}, 'feedback': None})}, {'role': 'assistant', 'content': 'null'}]}
                yield go, g1, g2, g3
        lg.close()
    def ho_features(s):                                    # patch_ho_loop.py: the ho= input of the current (window, site), rounded as in training
        k = s.cur_k
        if k not in s.ho_feat:
            lp = os.path.join(s.D, f'req_{k:04d}_load.csv'); pp = os.path.join(s.D, f'req_{k - 1:04d}_load.csv')
            load = list(csv.DictReader(open(lp))) if os.path.exists(lp) else []
            prev = {int(float(r['site'])): C3._r(r['vehicles']) for r in csv.DictReader(open(pp))} if k > 0 and os.path.exists(pp) else None
            s.ho_feat[k] = C3.ho_features(load, s._wait(k)[1], prev)
        s.ho_cur = s.ho_feat[k].get(s.site) or dict(site=s.site, veh=0, dveh=0, q=0, hol=0, loss=0, nb=None, off=0)
        return s.ho_cur
    def set_offset(s, off):                                # patch_ho_loop.py: Decide's offset for this site, applied in the next window (support-rule guard)
        if off is None or s.ho_cur is None: return None
        ap, fired = C3.guard(s.site, s.ho_cur['veh'], off)
        s.pcio.setdefault(s.cur_k, {})[s.site] = ap
        s.ho_log.write(f'{s.cur_k},{s.site},"{C3.ho_str(s.ho_cur)}",{off},{ap},{int(fired)}\n'); s.ho_log.flush()
        return {'llm_db': off, 'applied_db': ap, 'guard': fired}
    def live_obs(s, obs):
        """The enforcer's world for this zone = the live Observe summary of the window (no dataset, no future window)."""
        s.gobs[(s.site, s.cur_k)] = obs
    def override_obs(s, obs): return None                      # not used: the INPUT telemetry is replaced in begin()
    def set_policy(s, pol, ctx):
        s.cur_pol_id = pol.get('policy_id')
        x = pol['prb_priority']; l = pol['power_budget_dbm']
        sh = {'urllc': x['urllc_pct'], 'embb': x['embb_pct'], 'mmtc': x['mmtc_pct']}; tot = sum(sh.values()) or 1.0
        pavg = sum(sh[c] / tot * 10 ** (l[c] / 10) for c in sh)
        d = 10 * math.log10(max(pavg, 1e-9) / 10 ** (s.full / 10))
        if getattr(s, 'pmap', 'budget') == 'none': d = 0.0                        # L7: vehicle power budgets are not gNB power
        s.pending.setdefault(s.cur_k, {})[s.site] = d; s.ptag.setdefault(s.cur_k, {})[s.site] = (ctx or {}).get('scenario_tag')
        _o = [c for c in (x.get('priority_order') or []) if c in ('urllc', 'embb')]
        _w = (ctx or {}).get('qos_weights') or {}
        if 'urllc' in _w and 'embb' in _w: s.pfw.setdefault(s.cur_k, {})[s.site] = (float(_w['urllc']), float(_w['embb']))
        s.pprb.setdefault(s.cur_k, {})[s.site] = (int(x['urllc_pct']), int(x['embb_pct']), int(x['mmtc_pct']), _o[0] if _o else 'urllc')
        s.ppow.setdefault(s.cur_k, {})[s.site] = float((pol.get('power_budget_dbm') or {}).get('urllc', 23))
        s.ppol.setdefault(s.cur_k, {})[s.site] = (bool((pol.get('preemption') or {}).get('enabled')), (pol.get('interference_coordination') or {}).get('strategy', 'none'))
        out = {'k': s.cur_k, 'site': s.site, 'delta_db': round(d, 3), 'tag': (ctx or {}).get('scenario_tag')}
        if s.enf:
            g = s.gobs.get((s.site, s.cur_k + 1)) or s.gobs.get((s.site, s.cur_k))        # next window's telemetry if the dataset has it, else this window's
            try:
                r_, inf = s.enf.run(s.site, s.cur_k, g, pol, ctx) if g is not None else (0.0, None)
                if inf is None and g is None: raise RuntimeError('no dataset telemetry for this cell/window')
            except Exception as e:
                r_, inf = 0.0, None; s.enf.n_fail += 1
                if s.enf.n_fail <= 3: print('ENFORCER failed:', repr(e), flush=True)
            s.enf_pend.setdefault(s.cur_k, {})[s.site] = r_; out['enforcer'] = inf
        return out
    def feedback(s, obs):
        # Act was trained with feedback = the outcome of THIS policy in the NEXT window (future at decision time), so live Act runs
        # without feedback (an in-distribution case: last window of each trace). Escalation on measured outcomes = post-hoc analysis.
        return None
    def measured_feedback(s, obs):   # kept for post-hoc use; NOT passed to Act live (the guard would flag it as stale)
        q = obs['qos_status']
        return {'policy_id': s.cur_pol_id, 'window_s': obs['window_s'], 'auth_ok': True,
                'enforcer': {'applied': True, 'violations': [], 'prb_util_pct': round(100 * float((obs.get('resource_state') or {}).get('offered_load_ratio', 0) or 0), 1)},
                'observed': {'severity': q['severity'], 'mean_loss_pct': q['mean_loss_pct'], 'mean_delay_ms': q['mean_delay_ms'], 'frac_loss_gt_10pct': q['frac_loss_gt_10pct']},
                'emergency_event_observed': bool(obs.get('special_events'))}
    def finish_all(s):
        if s.enf: print(s.enf.summary(), flush=True)
        if s.cur_k is not None:
            while s.next_k <= s.cur_k: s._respond(s.next_k)
        while True:                                            # answer the remaining windows (no new decisions) until ns-3 ends
            rdy = os.path.join(s.D, f'req_{s.next_k:04d}.ready'); t0 = time.time()
            while not os.path.exists(rdy):
                if os.path.exists(os.path.join(s.D, 'end.flag')): print('ns-3 finished; live loop done'); return
                if time.time() - t0 > s.timeout: print('timeout waiting for ns-3; stopping'); return
                time.sleep(0.2)
            s._respond(s.next_k)
