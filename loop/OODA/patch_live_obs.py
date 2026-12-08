#!/usr/bin/env python3
"""Adds the LIVE Observe input to the ns-3 closed loop:  python patch_live_obs.py   (run inside the OODA folder)

  ooda_loop.py   new flags --ns3_live_obs, --live_traj, --live_routes, --live_zone, --live_min_vehicles, --live_net,
                 --live_operator_mode, --live_oem_min_embb, --live_regulatory, and --engine teacher (offline glue test, no GPU).
                 With --ns3_live_obs the loop no longer reads test records: every window it builds the Observe input of every
                 zone from ns-3 + SUMO (live_observe.py) and runs Observe -> Orient -> Decide -> Act on it. There is no gold
                 answer for live inputs, so the gold-agreement statistics are reported as n/a.
  ns3_bridge.py  live_chains() generator, begin() leaves live inputs untouched, the enforcer reads the live Observe summary,
                 live_obs_log.csv records the regular-vehicle count of every zone in every window and whether it was decided.
Writes ooda_loop.py.bak_live / ns3_bridge.py.bak_live first. Safe to run once; refuses to run twice."""
import shutil, sys

def patch(path, reps):
    s = open(path, encoding='utf-8-sig').read()
    if 'ns3_live_obs' in s or 'live_chains' in s: sys.exit(f'{path}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{path}: anchor not found exactly once:\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(path, path + '.bak_live'); open(path, 'w', encoding='utf-8').write(s); print('patched', path)

# ------------------------------------------------------------------------------------------------ ooda_loop.py
patch('ooda_loop.py', [
("ap.add_argument('--engine', default='hf', choices=['hf', 'llama'],",
 "ap.add_argument('--engine', default='hf', choices=['hf', 'llama', 'teacher'],"),
("a = ap.parse_args()\n",
 "ap.add_argument('--ns3_live_obs', action='store_true', help='LIVE Observe input: every window, every zone with >= MIN_VEHICLES_PER_ZONE regular vehicles, built from ns-3 + SUMO (live_observe.py) instead of stored test records')\n"
 "ap.add_argument('--live_traj', default=None, help='the SUMO trajectory CSV ns-3 replays (vehicle_id,time,x,y,speed), e.g. traj_S7.csv')\n"
 "ap.add_argument('--live_routes', default='', help='comma-separated SUMO route files with the vTypes (emergency vehicles = vClass emergency/authority)')\n"
 "ap.add_argument('--live_zone', default='nearest', choices=['nearest', 'serving'], help='zone of a vehicle: nearest site (as in the dataset) or ns-3 serving cell')\n"
 "ap.add_argument('--live_min_vehicles', type=int, default=None, help='minimum regular vehicles for a zone to be decided (default config.MIN_VEHICLES_PER_ZONE = 3, as in training)')\n"
 "ap.add_argument('--live_net', default=None, help='optional SUMO .net.xml (needs sumolib) to fill worst_edges with edge ids')\n"
 "ap.add_argument('--live_operator_mode', default='normal', choices=['normal', 'energy_saving']); ap.add_argument('--live_oem_min_embb', type=int, default=0, help='0 = no OEM contract')\n"
 "ap.add_argument('--live_regulatory', default='none', choices=['none', 'tmc_emergency_corridor', 'regional_power_cap', 'safety_zone_mandate'])\n"
 "a = ap.parse_args()\n"
 "if a.ns3_live_obs and a.cl_mode != 'ns3': sys.exit('--ns3_live_obs needs --cl_mode ns3')\n"
 "if a.ns3_live_obs and not a.live_traj: sys.exit('--ns3_live_obs needs --live_traj (the SUMO trajectory CSV ns-3 replays)')\n"
 "if a.engine == 'teacher' and a.compact: sys.exit('--engine teacher runs the rule teachers on full JSON prompts: drop --compact/--compact2')\n"),
("obs_rows = [r for r in rows('observe') if",
 "obs_rows = [] if a.ns3_live_obs else [r for r in rows('observe') if"),
("for r in rows('orient'):\n", "for r in ([] if a.ns3_live_obs else rows('orient')):\n"),
("decide_by_orient = {r['id'][:-2]: r for r in rows('decide')}", "decide_by_orient = {r['id'][:-2]: r for r in ([] if a.ns3_live_obs else rows('decide'))}"),
("act_by_decide = {r['decide_id']: r for r in rows('act') if r['kind'] == 'clean'}", "act_by_decide = {r['decide_id']: r for r in ([] if a.ns3_live_obs else rows('act')) if r['kind'] == 'clean'}"),
("print(f'{len(chains)} test windows with a complete gold chain', flush=True)",
 "if not a.ns3_live_obs: print(f'{len(chains)} test windows with a complete gold chain', flush=True)"),
("    n0 = len(chains); chains = CL.group(chains)\n    print(f'closed loop ({a.cl_mode}):",
 "    if a.ns3_live_obs:\n"
 "        import live_observe as LOB, config as C\n"
 "        _LO = LOB.LiveObserve(a.live_traj, [p for p in a.live_routes.split(',') if p], zone=a.live_zone, min_vehicles=a.live_min_vehicles, net=a.live_net)\n"
 "        _env = {'operator_slos': {'max_loss_pct': C.LOSS_VIOLATION_PCT, 'max_delay_ms': C.DELAY_VIOLATION_MS}, 'operator_mode': a.live_operator_mode,\n"
 "                'oem_contract': ({'name': 'OEM-A', 'min_embb_mbps': a.live_oem_min_embb} if a.live_oem_min_embb else None), 'regulatory_context': a.live_regulatory}\n"
 "        chains = CL.live_chains(_LO, _env)\n"
 "        print(f'closed loop (ns3, LIVE Observe): every window, every zone with >= {_LO.min_n} regular vehicles; operator context {_env}', flush=True)\n"
 "if CL and not a.ns3_live_obs:\n"
 "    n0 = len(chains); chains = CL.group(chains)\n    print(f'closed loop ({a.cl_mode}):"),
# teacher engine (offline glue test on live inputs, no GPU)
("elif a.engine == 'llama':\n",
 "elif a.engine == 'teacher':\n"
 "    import build_orient as BO, build_decide as BD\n"
 "    def gen(agent, messages, gold):\n"
 "        TOK['n'] = 0; inp = json.loads(messages[1]['content'])\n"
 "        if agent == 'observe': return J(OR.observe_rules(inp)), 0.0\n"
 "        if agent == 'orient':\n"
 "            o = inp['observe_summary']; r = inp['intent_registry']; tag = BO.classify(o); sev = o['qos_status']['severity']\n"
 "            oem = r['oem_contract']; act_, sup, conf = BO.resolve(tag, sev, r['regulatory_context'], r['operator_mode'], oem)\n"
 "            return J({'scenario_tag': tag, 'confidence': BO.confidence(tag, o, conf), 'qos_weights': BO.weights(tag, sev, act_, r['regulatory_context']),\n"
 "                      'constraint_overrides': BO.overrides(tag, sev, r['regulatory_context'], o['special_events']), 'active_intents': act_,\n"
 "                      'intent_resolution': {'conflict_type': conf, 'suppressed_intents': sup}, 'rag_refs': BO.rag_refs(tag, r['regulatory_context'], conf),\n"
 "                      'rationale': BO.rationale(tag, o, r['regulatory_context'], conf, sup)}), 0.0\n"
 "        if agent == 'decide':\n"
 "            ctx = inp['context']; res = BD.rule(ctx['qos_weights'], ctx['constraint_overrides'], ctx['scenario_tag'], inp['cell_state']['qos']['severity'])\n"
 "            return J(BD.to_policy(res, ctx['constraint_overrides'], 'teacher')), 0.0\n"
 "        return J(BA.act_teacher(inp)[0]), 0.0\n"
 "elif a.engine == 'llama':\n"),
# main loop: gold is absent for live inputs
("        gold_pol, gold_act = json.loads(g2['messages'][2]['content']), json.loads(g3['messages'][2]['content'])\n",
 "        gold_pol, gold_act = json.loads(g2['messages'][2]['content']), json.loads(g3['messages'][2]['content'])\n"
 "        LIVE = bool(go.get('live')); PID = gold_pol['policy_id'] if gold_pol else go['pid']\n"
 "        if LIVE: tr.update({'live': True, 'site': go['site'], 'k': go['k'], 'n_regular': go['n_regular']})\n"),
("        if CL and a.cl_mode == 'enforcer': tr['cl_qos_override'] = CL.override_obs(obs)\n",
 "        if CL and a.cl_mode == 'enforcer': tr['cl_qos_override'] = CL.override_obs(obs)\n"
 "        if LIVE: CL.live_obs(obs); tr['observe'] = obs\n"),
("        stats['scenario_match'] += ctx['scenario_tag'] == gold_ctx['scenario_tag']; stats['load_match'] += obs['load_level'] == gold_obs['load_level']\n",
 "        if not LIVE: stats['scenario_match'] += ctx['scenario_tag'] == gold_ctx['scenario_tag']; stats['load_match'] += obs['load_level'] == gold_obs['load_level']\n"),
("C2.decode_decide2(t, ctx, CB, gold_pol['policy_id'])", "C2.decode_decide2(t, ctx, CB, PID)"),
("K.decode_decide(t, ctx, gold_pol['policy_id'])", "K.decode_decide(t, ctx, PID)"),
("        pol['policy_id'] = gold_pol['policy_id']             # glue assigns the id (the LLM cannot know a random hash)\n",
 "        pol['policy_id'] = PID                                # glue assigns the id (the LLM cannot know a random hash)\n"),
("        stats['prb_exact'] += pol['prb_priority'] == gold_pol['prb_priority']\n        tr['context'] = ctx; tr['policy'] = pol; tr['prb_matches_cplex'] = pol['prb_priority'] == gold_pol['prb_priority']\n",
 "        if not LIVE: stats['prb_exact'] += pol['prb_priority'] == gold_pol['prb_priority']\n        tr['context'] = ctx; tr['policy'] = pol; tr['prb_matches_cplex'] = None if LIVE else pol['prb_priority'] == gold_pol['prb_priority']\n"),
("        dec_match = cmd['escalation']['escalate'] == gold_act['escalation']['escalate']      # gold Act itself escalates when QoS persists\n"
 "        stats['act_decision_match'] += dec_match\n"
 "        chain_ok = ok1 and ok2 and ok3 and ok4 and feas and dec_match and (bool(cmd['e2_control']) == bool(gold_act['e2_control']))\n",
 "        if LIVE: dec_match = None; chain_ok = bool(ok1 and ok2 and ok3 and ok4 and feas)              # no gold answer for live inputs\n"
 "        else:\n"
 "            dec_match = cmd['escalation']['escalate'] == gold_act['escalation']['escalate']      # gold Act itself escalates when QoS persists\n"
 "            stats['act_decision_match'] += dec_match\n"
 "            chain_ok = ok1 and ok2 and ok3 and ok4 and feas and dec_match and (bool(cmd['e2_control']) == bool(gold_act['e2_control']))\n"),
("                   'act_matches_gold': cmd == gold_act, 'cmd': cmd})\n        stats['act_exact'] += cmd == gold_act\n",
 "                   'act_matches_gold': None if LIVE else cmd == gold_act, 'cmd': cmd})\n        stats['act_exact'] += (not LIVE) and cmd == gold_act\n"),
("print(f'  window {i + 1}/{len(chains)}', flush=True)", "print(f'  window {i + 1}/{len(chains) if isinstance(chains, list) else \'live\'}', flush=True)"),
("print(f'  window {i + 1}/{len(chains)}  chain_ok=", "print(f'  window {i + 1}/{len(chains) if isinstance(chains, list) else \'live\'}  chain_ok="),
("print(f'  orient scenario_tag matches gold   {stats[\"scenario_match\"] / n:.1%}')\n",
 "if a.ns3_live_obs: print('  LIVE Observe: no gold answers exist for live inputs, so the gold-agreement lines below are not applicable (0 by construction);'\n"
 "                         '  FULL CHAIN OK = all hops schema-valid and the policy feasible')\n"
 "print(f'  orient scenario_tag matches gold   {stats[\"scenario_match\"] / n:.1%}')\n"),
])

# ------------------------------------------------------------------------------------------------ ns3_bridge.py
patch('ns3_bridge.py', [
("        cells, ues = s._wait(k); s.cur_k, s.site = k, site\n        inp = json.loads(go['messages'][1]['content'])\n",
 "        cells, ues = s._wait(k); s.cur_k, s.site = k, site\n"
 "        if go.get('live'): return {'k': k, 'site': site, 'live': True}        # LIVE Observe: the input already IS the live measurement\n"
 "        inp = json.loads(go['messages'][1]['content'])\n"),
("    def override_obs(s, obs): return None",
 "    # ---------- LIVE Observe (ooda_loop --ns3_live_obs)\n"
 "    def live_chains(s, LO, env):\n"
 "        \"\"\"Generator of (observe, orient, decide, act) environment records built from ns-3 + SUMO, window by window.\n"
 "        Closes window k-1 (writes resp) before waiting for req_k, exactly like begin() does.\"\"\"\n"
 "        J = lambda x: json.dumps(x, separators=(',', ':'))\n"
 "        nW = int(round((s.t1 - s.tstart) / 5.0)); s.eps = list(range(nW)); s.W = 1\n"
 "        lg = open(os.path.join(s.D, 'live_obs_log.csv'), 'a'); lg.write('k,t_start,zone,n_regular,decided,emergency\\n')\n"
 "        for k in range(nW):\n"
 "            while s.next_k < k: s._respond(s.next_k)\n"
 "            cells, ues = s._wait(k); r0 = next(iter(cells.values())); ws, we = float(r0['t_start']), float(r0['t_end'])\n"
 "            inputs, counts = LO.window(ues, ws, we)\n"
 "            for z in sorted(counts): lg.write(f\"{k},{ws},{z},{counts[z]},{int(z in inputs)},{int(bool(inputs.get(z, {}).get('emergency_vehicles')))}\\n\")\n"
 "            lg.flush()\n"
 "            for z in sorted(inputs):\n"
 "                pid = 'P-' + __import__('hashlib').md5(f'live-{s.D}-{k}-{z}'.encode()).hexdigest()[:8]\n"
 "                go = {'id': f'LIVE-cell-C{z:02d}-{int(ws)}', 'situation': 'LIVE', 'cell': f'C{z:02d}', 'live': True, 'k': k, 'site': z, 'pid': pid,\n"
 "                      'n_regular': counts[z], 'messages': [{'role': 'system', 'content': C.OBSERVE_SYSTEM_PROMPT}, {'role': 'user', 'content': J(inputs[z])}, {'role': 'assistant', 'content': 'null'}]}\n"
 "                g1 = {'messages': [{'role': 'system', 'content': C.ORIENT_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'intent_registry': env, 'retrieved_snippets': []})}, {'role': 'assistant', 'content': 'null'}]}\n"
 "                g2 = {'messages': [{'role': 'system', 'content': C.DECIDE_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'system_model': C.SYSTEM_MODEL})}, {'role': 'assistant', 'content': 'null'}]}\n"
 "                g3 = {'messages': [{'role': 'system', 'content': C.ACT_SYSTEM_PROMPT}, {'role': 'user', 'content': J({'constraints': {'max_vehicle_power_dbm': C.SYSTEM_MODEL['max_vehicle_power_dbm']}, 'feedback': None})}, {'role': 'assistant', 'content': 'null'}]}\n"
 "                yield go, g1, g2, g3\n"
 "        lg.close()\n"
 "    def live_obs(s, obs):\n"
 "        \"\"\"The enforcer's world for this zone = the live Observe summary of the window (no dataset, no future window).\"\"\"\n"
 "        s.gobs[(s.site, s.cur_k)] = obs\n"
 "    def override_obs(s, obs): return None"),
])
print('done: run the loop with --ns3_live_obs --live_traj <traj CSV> --live_routes <route files> (see RUN_LIVE.md)')
