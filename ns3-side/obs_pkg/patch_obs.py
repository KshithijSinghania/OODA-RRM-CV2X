#!/usr/bin/env python3
"""Observe fix + offset exploration mode. Scenario only. Apply after ofdma_pkg/patch_ofdma.py.
usage:  python3 obs_pkg/patch_obs.py scratch/indore-nr-12cell.cc   then ./ns3 build
  --obsAll=1        (with --ctrlDir) req_KKKK_ue.csv lists EVERY vehicle that sent or received anything in the window, with its
                    packets/bytes/loss/delay summed over ALL its flows (downlink + uplink, every class) and a last column 'class'
                    (urllc / embb / mmtc; 'all' outside profile P1). Without it the file keeps only the URLLC downlink flow (about a
                    third of the vehicles in P1). The analysis files (_ns3_5s, _cells_5s, _class_5s) are not changed.
  --ctrlNoWait=1    (with --ctrlDir) write the req_ files every window but do not wait for a loop (no resp_ needed): data runs.
  --cioExplore=SEED (needs --ctrlDir --ctrlNoWait=1) exploration of handover offsets for the agents' training data: every window, a
                    site with >= 20 connected vehicles (busy) whose hold has run out gets a new offset drawn uniformly from
                    {0,-3,-6,-9} dB and a hold of 2-6 windows (uniform); other sites 0 dB. Own random generator (seeded by SEED), so the
                    simulator's random streams are untouched. Log <outPrefix>_cio_5s.csv.
  None of the three: unchanged behaviour (checked by a 10 s run before/after).
Writes .bak_obs first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_obsAll' in s: sys.exit('already patched')
if 'g_ofdma' not in s: sys.exit('apply ofdma_pkg/patch_ofdma.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- Observe fix + offset exploration (patch_obs.py) */
static bool g_obsAll = false;       // --obsAll=1
static bool g_ctrlNoWait = false;   // --ctrlNoWait=1
static uint32_t g_cioExplore = 0;   // --cioExplore=SEED (0 = off)
static constexpr double EXPLORE_MIN_VEH = 20.0;
struct ObsCap
{
    bool on = false;
    double rsrp = 0, sinr = 0;
    uint32_t ho = 0;
    uint64_t prio = 0;
};
struct ObsAgg
{
    uint64_t txP = 0, rxP = 0, txB = 0, rxB = 0;
    double dly = 0, jit = 0;
};
static std::vector<ObsCap> g_obsCap;           // values the URLLC-flow report already took this window (before its reset)
static std::map<FlowId, Prev> g_obsPrev;       // own per-flow counters (the analysis counters stay untouched)
static std::string g_obsReq;
static std::map<uint32_t, double> g_cioLastVeh; // site -> connected vehicles in the last window
static std::map<uint32_t, int> g_expHold;
static std::mt19937 g_expRng;

'''

OBS = r'''    if (g_obsAll && !g_ctrlDir.empty()) // patch_obs.py: every vehicle, every flow
    {
        std::map<uint32_t, ObsAgg> agg;
        for (const auto& kv : g_ctx.monitor->GetFlowStats())
        {
            const Ipv4FlowClassifier::FiveTuple t = g_ctx.classifier->FindFlow(kv.first);
            uint32_t i;
            if (t.sourceAddress == g_ctx.remoteHost && ipToUe.count(t.destinationAddress))
            {
                i = ipToUe[t.destinationAddress];
            }
            else if (t.destinationAddress == g_ctx.remoteHost && ipToUe.count(t.sourceAddress))
            {
                i = ipToUe[t.sourceAddress];
            }
            else
            {
                continue;
            }
            const FlowMonitor::FlowStats& fs = kv.second;
            Prev& q = g_obsPrev[kv.first];
            ObsAgg& a = agg[i];
            a.txP += fs.txPackets - q.txP;
            a.rxP += fs.rxPackets - q.rxP;
            a.txB += fs.txBytes - q.txB;
            a.rxB += fs.rxBytes - q.rxB;
            a.dly += fs.delaySum.GetSeconds() - q.delay;
            a.jit += fs.jitterSum.GetSeconds() - q.jitter;
            q.txP = fs.txPackets;
            q.rxP = fs.rxPackets;
            q.txB = fs.txBytes;
            q.rxB = fs.rxBytes;
            q.delay = fs.delaySum.GetSeconds();
            q.jitter = fs.jitterSum.GetSeconds();
        }
        std::ostringstream o;
        for (const auto& [i, a] : agg)
        {
            if (a.txP == 0)
            {
                continue;
            }
            double rsrp, sinr;
            uint32_t ho;
            uint64_t prio;
            if (i < g_obsCap.size() && g_obsCap[i].on)
            {
                rsrp = g_obsCap[i].rsrp;
                sinr = g_obsCap[i].sinr;
                ho = g_obsCap[i].ho;
                prio = g_obsCap[i].prio;
            }
            else
            {
                UeWin& w = g_ueWin[i];
                rsrp = w.rn ? 10.0 * std::log10(w.rsrpSum / w.rn) : std::nan("");
                sinr = w.n ? 10.0 * std::log10(w.sinrSum / w.n) : std::nan("");
                ho = w.ho;
                prio = PrioDelta(i);
                const bool hasUrllcDl = !(g_profile == 1 && i < g_vclass.size() && g_vclass[i] != 0);
                if (!hasUrllcDl)
                {
                    w = UeWin(); // nobody else reads this vehicle's window values
                }
            }
            const uint64_t lost = a.txP > a.rxP ? a.txP - a.rxP : 0;
            const Vector pos = DynamicCast<MobilityModel>(g_ctx.ueDevs.Get(i)->GetNode()->GetObject<MobilityModel>())->GetPosition();
            static const char* CLS[3] = {"urllc", "embb", "mmtc"};
            const char* cls = (g_profile == 1 && i < g_vclass.size() && g_vclass[i] >= 0 && g_vclass[i] < 3) ? CLS[g_vclass[i]] : "all";
            o << g_ctx.ids[i] << "," << ServingSite(i) << "," << a.txP << "," << a.rxP << "," << 100.0 * lost / a.txP << ","
              << (a.rxP ? 1000.0 * a.dly / a.rxP : 0.0) << "," << rsrp << "," << sinr << "," << pos.x << "," << pos.y << "," << ho << ","
              << (a.rxP > 1 ? 1000.0 * a.jit / a.rxP : 0.0) << "," << a.txB << "," << a.rxB << ","
              << ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << "," << prio << "," << (i < g_camRx.size() ? g_camRx[i] : 0.0) << ","
              << (g_emIds.count(g_ctx.ids[i]) ? "emergency" : "none") << "," << cls << "\n";
        }
        g_obsReq = o.str();
        for (auto& c : g_obsCap)
        {
            c = ObsCap();
        }
    }
'''

EXPL = r'''        const int nch = g_ctrlNoWait ? 0 : CtrlWaitApply(k); // patch_obs.py: data runs do not wait for a loop
        if (g_cioExplore > 0) // patch_obs.py: offset exploration for training data
        {
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                const bool busy = g_cioLastVeh.count(c) && g_cioLastVeh[c] >= EXPLORE_MIN_VEH;
                if (!busy)
                {
                    g_cio.erase(c);
                    g_expHold[c] = 0;
                    continue;
                }
                if (g_expHold[c] <= 0)
                {
                    g_cio[c] = -3.0 * static_cast<double>(g_expRng() % 4);
                    g_expHold[c] = 2 + static_cast<int>(g_expRng() % 5);
                }
                g_expHold[c]--;
            }
            CioApply();
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                g_cioLog << k << "," << we + g_tOffset << "," << c << "," << (g_cio.count(c) ? g_cio[c] : 0.0) << "\n";
            }
            g_cioLog.flush();
        }
'''

reps = [
    ('/* ---------------------------------------------------------------- cell individual offsets (patch_cio.py) */\n',
     None),  # placeholder, handled below (globals must follow Prev/UeWin definitions)
]
# globals: after struct UeWin's definition block and Prev (both defined before SiteOfCell); insert right before patch_cio's globals
anchor_g = '/* ---------------------------------------------------------------- cell individual offsets (patch_cio.py) */\n'
if s.count(anchor_g) != 1: sys.exit('cio globals anchor not found exactly once (send me the file)')
if s.index('struct UeWin') > s.index(anchor_g) or s.index('struct Prev') > s.index(anchor_g): sys.exit('unexpected order of definitions (send me the file)')
s = s.replace(anchor_g, GLOBALS + anchor_g)

if '#include <random>' not in s:
    if s.count('#include "ns3/nr-module.h"\n') != 1: sys.exit('include anchor not found (send me the file)')
    s = s.replace('#include "ns3/nr-module.h"\n', '#include "ns3/nr-module.h"\n\n#include <random> // patch_obs.py\n')

reps = [
    ('        UeWin& w = g_ueWin[i];\n        const double rsrp = w.rn ? 10.0 * std::log10(w.rsrpSum / w.rn) : std::nan("");\n        const double sinr = w.n ? 10.0 * std::log10(w.sinrSum / w.n) : std::nan("");\n',
     '        UeWin& w = g_ueWin[i];\n        const double rsrp = w.rn ? 10.0 * std::log10(w.rsrpSum / w.rn) : std::nan("");\n        const double sinr = w.n ? 10.0 * std::log10(w.sinrSum / w.n) : std::nan("");\n'
     '        if (g_obsAll && i < g_obsCap.size()) // patch_obs.py: keep this window\'s values for the all-vehicle report\n        {\n'
     '            g_obsCap[i].on = true;\n            g_obsCap[i].rsrp = rsrp;\n            g_obsCap[i].sinr = sinr;\n            g_obsCap[i].ho = w.ho;\n        }\n'),
    ('<< PrioDelta(i) <<', '<< (i < g_obsCap.size() ? (g_obsCap[i].prio = PrioDelta(i)) : PrioDelta(i)) <<'),
    ('    for (uint32_t c = 0; c < N_SITES; ++c)\n    {\n        const Cell& k = cells[c];\n',
     OBS + '    for (uint32_t c = 0; c < N_SITES; ++c)\n    {\n        const Cell& k = cells[c];\n'),
    ('cam_rx,cam_role\\n" << ueReq.str();\n',
     'cam_rx,cam_role" << (g_obsAll ? ",class\\n" + g_obsReq : "\\n" + ueReq.str()); // patch_obs.py\n'),
    ('        g_cioAcc.clear();\n',
     '        for (const auto& [st, ca] : g_cioAcc) // patch_obs.py: busy sites for exploration\n        {\n'
     '            g_cioLastVeh[st] = ca.ticks > 0 ? ca.veh / ca.ticks : 0.0;\n        }\n        g_cioAcc.clear();\n'),
    ('        const int nch = CtrlWaitApply(k);\n', EXPL),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("obsAll", "1 = req_KKKK_ue.csv lists every vehicle, all flows summed, plus its class (patch_obs.py)", g_obsAll);\n'
     '    cmd.AddValue("ctrlNoWait", "1 = write req_ files but do not wait for a loop: data runs (patch_obs.py)", g_ctrlNoWait);\n'
     '    cmd.AddValue("cioExplore", "SEED > 0 = random handover offsets at busy sites, for training data (patch_obs.py)", g_cioExplore);\n'
     '    cmd.AddValue("diag",'),
    ('    if (g_cioCtrl && !g_cioFixed.empty())\n',
     '    if (g_cioExplore > 0) // patch_obs.py\n    {\n'
     '        if (ctrlDir.empty() || !g_ctrlNoWait || g_cioCtrl || !g_cioFixed.empty())\n        {\n'
     '            NS_FATAL_ERROR("--cioExplore needs --ctrlDir and --ctrlNoWait=1, and no --cioCtrl/--cioFixed");\n        }\n'
     '        g_expRng.seed(g_cioExplore);\n'
     '        g_cioLog.open(outPrefix + "_cio_5s.csv");\n        g_cioLog << std::fixed << std::setprecision(3) << "k,t_end,site,cio_db\\n";\n'
     '        std::cout << "CIO: exploration, seed " << g_cioExplore << " (busy sites >= " << EXPLORE_MIN_VEH << " vehicles; 0/-3/-6/-9 dB, hold 2-6 windows)" << std::endl;\n    }\n'
     '    if ((g_obsAll || g_ctrlNoWait) && ctrlDir.empty())\n    {\n        NS_FATAL_ERROR("--obsAll/--ctrlNoWait need --ctrlDir");\n    }\n'
     '    if (g_cioCtrl && !g_cioFixed.empty())\n'),
    ('    if (!g_cio.empty())\n    {\n        Simulator::Schedule(Seconds(0.0), &CioApply); // patch_cio.py: fixed check arm\n    }\n',
     '    g_obsCap.assign(g_ctx.ids.size(), ObsCap()); // patch_obs.py\n'
     '    if (!g_cio.empty())\n    {\n        Simulator::Schedule(Seconds(0.0), &CioApply); // patch_cio.py: fixed check arm\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_obs'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
