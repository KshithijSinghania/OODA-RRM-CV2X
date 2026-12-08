#!/usr/bin/env python3
"""Step B1, scenario side: link adaptation. Needs patch_olla_nr.py in contrib/nr (and patch_diag.py before this).
usage:  python3 patch_la.py scratch/indore-nr-12cell.cc   then ./ns3 build
  --olla=1    standard outer-loop link adaptation for every vehicle, target first-transmission BLER 10 %
              (simulator realism: goes into EVERY arm from now on = A1; not a controller gain)
  --laCtrl=1  controller (needs --olla=1): every 100 ms each vehicle gets a target first-transmission BLER of
              1 % instead of 10 % while it is PROTECTED, else 10 %. Protected =
                (a) its downlink currently uses the 5QI-75 emergency flow (set by the 5 s plan's emergency cells), or
                (b) early warning of a handover: in its latest measurement reports (at most 0.5 s old) a neighbour
                    cell's RSRP is within 3 dB of the serving cell's (the A3 hysteresis; the information a gNB gets
                    from an early A3-type report it configures). The handover itself still needs +3 dB for 256 ms.
              All values fixed before any run (2026-11-29); none tuned on results.
Output with --olla=1: <outPrefix>_la_5s.csv per vehicle and 5 s window: first transmissions, NACKs, first-transmission
BLER, mean offset (MCS steps), mean target, share of feedback while protected.
Writes .bak_la first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_laCtrl' in s: sys.exit('already patched')
for need in ('g_diag', 'class OodaSender'):
    if need not in s: sys.exit(f'{need} missing: apply patch_diag.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- link adaptation (patch_la.py) */
static bool g_olla = false;   // --olla=1: standard OLLA, target 10 % (all arms from step B1 on)
static bool g_laCtrl = false; // --laCtrl=1: controller sets 1 % for protected vehicles
static constexpr double LA_T_DEFAULT = 0.10, LA_T_PROTECT = 0.01, LA_EARLY_DB = 3.0, LA_REPORT_AGE_S = 0.5;
static std::vector<std::map<uint16_t, std::pair<double, double>>> g_laRsrp; // per vehicle: cellId -> (RSRP dBm, time)
static std::vector<double> g_laT;                                          // per vehicle: target now
static std::unordered_map<uint32_t, uint32_t> g_laKey;                    // (cellId << 16 | rnti) -> vehicle
struct LaWin
{
    uint32_t n = 0, nack = 0, prot = 0;
    double off = 0.0, t = 0.0;
};
static std::vector<LaWin> g_laWin;
static std::ofstream g_laLog;

'''

FUNCS = r'''/* ---------------------------------------------------------------- link adaptation (patch_la.py) */
static void
LaTick()
{
    const double now = Simulator::Now().GetSeconds();
    g_laKey.clear();
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i)
    {
        Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetRrc();
        const uint16_t cid = rrc->GetCellId();
        g_laKey[(static_cast<uint32_t>(cid) << 16) | rrc->GetRnti()] = i;
        double t = LA_T_DEFAULT;
        if (g_laCtrl)
        {
            bool prot = i < g_snd.size() && g_snd[i] && g_snd[i]->IsPrio(); // (a) on the 5QI-75 flow now
            if (!prot && i < g_laRsrp.size())                               // (b) early handover warning
            {
                const auto sv = g_laRsrp[i].find(cid);
                if (sv != g_laRsrp[i].end() && now - sv->second.second <= LA_REPORT_AGE_S)
                {
                    for (const auto& [c, v] : g_laRsrp[i])
                    {
                        if (c != cid && now - v.second <= LA_REPORT_AGE_S && v.first >= sv->second.first - LA_EARLY_DB)
                        {
                            prot = true;
                            break;
                        }
                    }
                }
            }
            t = prot ? LA_T_PROTECT : LA_T_DEFAULT;
        }
        g_laT[i] = t;
    }
    Simulator::Schedule(MilliSeconds(100), &LaTick);
}

static double
LaTarget(uint16_t cellId, uint16_t rnti)
{
    const auto it = g_laKey.find((static_cast<uint32_t>(cellId) << 16) | rnti);
    return it == g_laKey.end() ? -1.0 : g_laT[it->second]; // -1 = scheduler default (10 %)
}

static void
LaLog(uint16_t cellId, uint16_t rnti, bool ack, double off, double t)
{
    const auto it = g_laKey.find((static_cast<uint32_t>(cellId) << 16) | rnti);
    if (it == g_laKey.end())
    {
        return;
    }
    LaWin& w = g_laWin[it->second];
    w.n++;
    w.nack += ack ? 0 : 1;
    w.prot += t < LA_T_DEFAULT - 1e-9 ? 1 : 0;
    w.off += off;
    w.t += t;
}

static void
LaDump(double ws)
{
    const double we = ws + WINDOW_SIZE;
    for (uint32_t i = 0; i < g_laWin.size(); ++i)
    {
        const LaWin& w = g_laWin[i];
        if (w.n > 0)
        {
            g_laLog << g_ctx.ids[i] << "," << ws + g_tOffset << "," << we + g_tOffset << "," << w.n << "," << w.nack << ","
                    << double(w.nack) / w.n << "," << w.off / w.n << "," << w.t / w.n << "," << double(w.prot) / w.n << "\n";
        }
        g_laWin[i] = LaWin();
    }
    Simulator::Schedule(Seconds(WINDOW_SIZE), &LaDump, we);
}

'''

reps = [
    ('/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, --diag=1) */\n',
     GLOBALS + '/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, --diag=1) */\n'),
    ('    uint64_t m_prioPkts = 0;\n',
     '    uint64_t m_prioPkts = 0;\n    bool IsPrio() const\n    {\n        return m_prio;\n    }\n'),
    ('    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())\n',
     '    if (std::isfinite(rsrp) && idx < g_laRsrp.size())\n    {\n'
     '        g_laRsrp[idx][cellId] = {rsrp, Simulator::Now().GetSeconds()}; // latest report per cell (patch_la.py)\n    }\n'
     '    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())\n'),
    ('/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, fix_diag.py) */\n',
     FUNCS + '/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, fix_diag.py) */\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("olla", "1 = standard outer-loop link adaptation, target BLER 10 % (patch_la.py)", g_olla);\n'
     '    cmd.AddValue("laCtrl", "1 = controller: 1 % target for protected vehicles (needs --olla=1; patch_la.py)", g_laCtrl);\n'
     '    cmd.AddValue("diag",'),
    ('    cmd.Parse(argc, argv);\n',
     '    cmd.Parse(argc, argv);\n'
     '    if (g_laCtrl && !g_olla)\n    {\n        NS_FATAL_ERROR("--laCtrl=1 needs --olla=1");\n    }\n'
     '    if (g_olla)\n    {\n        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaEnabled", BooleanValue(true)); // [NR-API] patch_olla_nr.py\n'
     '        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaTargetBler", DoubleValue(LA_T_DEFAULT));\n    }\n'),
    ('    g_ueWin.assign(nUe, UeWin());\n',
     '    g_ueWin.assign(nUe, UeWin());\n    g_laRsrp.assign(nUe, {});\n    g_laT.assign(nUe, LA_T_DEFAULT);\n    g_laWin.assign(nUe, LaWin());\n'),
    ('    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n',
     '    if (g_olla)\n    {\n'
     '        if (!radioTraces)\n        {\n            NS_FATAL_ERROR("--olla=1 needs --radioTraces=1 (measurement reports)");\n        }\n'
     '        g_laLog.open(outPrefix + "_la_5s.csv");\n'
     '        g_laLog << std::fixed << std::setprecision(4) << "vehicle_id,window_start,window_end,first_tx,first_nack,bler,mean_offset,mean_target,protected_share\\n";\n'
     '        NrMacSchedulerNs3::s_ollaTarget = &LaTarget;\n        NrMacSchedulerNs3::s_ollaLog = &LaLog;\n'
     '        Simulator::Schedule(Seconds(0.05), &LaTick);\n        Simulator::Schedule(Seconds(WINDOW_SIZE), &LaDump, 0.0);\n'
     '        std::cout << "link adaptation: OLLA ON (target " << LA_T_DEFAULT << ")" << (g_laCtrl ? ", controller ON (protected target 0.01: 5QI-75 flow or neighbour within 3 dB)" : ", controller off") << "\\n";\n'
     '    }\n\n'
     '    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n'),
    ('    Simulator::Run();\n',
     '    Simulator::Run();\n    if (g_olla)\n    {\n        NrMacSchedulerNs3::s_ollaTarget = nullptr;\n        NrMacSchedulerNs3::s_ollaLog = nullptr;\n        g_laLog.close();\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_la'); open(p, 'w').write(s)
print('patched', p, '- needs patch_olla_nr.py in contrib/nr; now: ./ns3 build')
