"""Token-diet v3 for Decide = v2 (compact2.py) + one HANDOVER-OFFSET digit, taught by the DRL offset agent (teacher v2, offset field).

Decide in : <the v2 input>  ho=<site>,<veh>,<dveh>,<q>,<hol>,<loss>,<nb>,<off>
              site  = site index of the zone (0 = macro)
              veh   = vehicles served by the site in the window (req_KKKK_load.csv 'vehicles', rounded)
              dveh  = veh minus the previous window's veh (both rounded; 0 in the first window)
              q     = eMBB queue at the site in units of 100 bytes (req_load 'embb_q_bytes' / 100, rounded)
              hol   = largest URLLC head-of-line delay in ms (req_load 'urllc_hol_ms_max', rounded)
              loss  = packet loss of the vehicles the site serves, all classes, in % (req_KKKK_ue.csv, rounded)
              nb    = mean vehicles of the OTHER sites with >= 20 vehicles (rounded; '-' when there is none)
              off   = handover offset in force at the site, dB (req_load 'cio_db', rounded)
Decide out: UUUEEEPPPSMM O   = the v2 12-digit code + O, the offset level for the site in the next window: 0,1,2,3 = 0,-3,-6,-9 dB.

The label O is computed by the DRL agent (fitted Q-iteration, agent_fqi95_live.pkl) from the SAME rounded values the model sees, so the label is a
function of the prompt. The agent leaves 0 dB only when its predicted gain is >= 0.01 (margin, post-hoc, agreed 6 Dec).
Only the support rule below is applied as a deterministic guard (offsets the agent has seen too rarely at a site are not allowed).
Nothing in compact2.py changes; the v2 path is unchanged when this module is not used."""
import math

def _c2():
    import compact2                                           # imported on first use: the feature code works without the LLM stack
    return compact2

OFFSETS = [0, -3, -6, -9]
DECIDE_SYSTEM3 = ("DECIDE agent (C-V2X radio resource manager). Output only the 13-digit policy code: URLLC share, eMBB share, power levels, strategy, "
                  "MEC shares, handover offset level.")
BUSY = 20                                                     # the agent acts only at sites with >= 20 vehicles (as in exploration and training)
# support rule (fixed 5 Dec, before training): an offset is allowed at a site only if seen in >= 30 busy windows there (rounds 1-3 + fixed, loop, default runs)
ALLOWED = {0: (0, -3, -6, -9), 1: (0, -3, -6), 2: (0, -3, -6, -9), 3: (0, -3, -6, -9)}
LAST_OFF = None                                               # offset decoded from the last Decide output (read by the loop right after the hop)

def allowed(site, veh):
    return (0,) if veh < BUSY else ALLOWED.get(int(site), (0,))

def guard(site, veh, off):
    """-> (offset to apply, fired). Offsets outside the allowed set become 0 dB."""
    ok = off in allowed(site, veh)
    return (off if ok else 0), (not ok)

def _r(x):
    return int(math.floor(float(x) + 0.5))

def ho_features(load_rows, ue_rows, prev_veh=None):
    """load_rows: req_KKKK_load.csv rows (dicts); ue_rows: req_KKKK_ue.csv rows (dicts); prev_veh: {site: rounded veh of the previous window}.
    -> {site: dict(site, veh, dveh, q, hol, loss, nb, off)} with every value rounded exactly as shown to the model."""
    tx, lo = {}, {}
    for u in ue_rows:
        c = int(float(u['cell'])); t = float(u['tx_packets']); r = float(u['rx_packets'])
        tx[c] = tx.get(c, 0.0) + t; lo[c] = lo.get(c, 0.0) + max(0.0, t - r)
    veh = {int(float(r['site'])): float(r['vehicles']) for r in load_rows}
    out = {}
    for r in load_rows:
        s = int(float(r['site'])); v = _r(veh[s])
        others = [x for o, x in veh.items() if o != s and x >= BUSY]
        nb = _r(sum(others) / len(others)) if others else None
        pv = (prev_veh or {}).get(s, v)
        out[s] = dict(site=s, veh=v, dveh=v - pv, q=_r(float(r['embb_q_bytes']) / 100.0), hol=_r(float(r['urllc_hol_ms_max'])),
                      loss=_r(100.0 * lo.get(s, 0.0) / max(tx.get(s, 0.0), 1.0)), nb=nb, off=_r(float(r['cio_db'])))
    return out

def ho_str(f):
    return f"ho={f['site']},{f['veh']},{f['dveh']},{f['q']},{f['hol']},{f['loss']},{'-' if f['nb'] is None else f['nb']},{f['off']}"

def agent_row(f):
    """The DRL agent's input features rebuilt from the rounded values (same names as agent/fqi_long_live.py)."""
    return dict(veh=float(f['veh']), dveh=float(f['dveh']), leq=math.log1p(100.0 * f['q']), lhol=math.log1p(float(f['hol'])), loss=f['loss'] / 100.0,
                a_prev=float(f['off']), macro=int(f['site'] == 0), nb_veh=(float('nan') if f['nb'] is None else float(f['nb'])))

def decide_input3(ctx, obs, f):
    return _c2().decide_input2(ctx, obs) + ' ' + ho_str(f)

def encode_decide3(p, cb, off):
    return _c2().encode_decide2(p, cb) + str(OFFSETS.index(int(off)))

def decode_decide3(code, ctx, cb, policy_id='P-00000000'):
    """-> policy dict (exactly as v2); the offset in dB is left in LAST_OFF."""
    global LAST_OFF
    c = code.strip(); LAST_OFF = None
    if len(c) != 13 or not c.isdigit(): raise ValueError(f'decide v3 code must be 13 digits, got {c!r}')
    pol = _c2().decode_decide2(c[:12], ctx, cb, policy_id)
    LAST_OFF = OFFSETS[int(c[12])]                           # IndexError for 4-9: a decode failure, like any malformed code
    return pol
