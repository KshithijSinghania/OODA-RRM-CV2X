#!/usr/bin/env python3
"""Step B2 (busy cells serve URLLC first), scenario only - no 5G-LENA change. Apply after patch_la.py.
usage:  python3 patch_b2.py scratch/indore-nr-12cell.cc   then ./ns3 build
All flags need --olla=1 (A1 is the base of every arm from now on). Values fixed before any B2 run (2026-11-30):
  busy site       = at least LA_BUSY_N = 5 connected vehicles (100 ms tick), from step A: loss rises from 5 vehicles.
  --urllcFirst=1  rank 1: in a busy site the per-class split is URLLC first, shares URLLC:eMBB = 3:1 (eMBB keeps at
                  least 25 % of the symbols when it has data; leftover symbols still go to whoever has data). In a site
                  that is not busy, the 5 s plan's split (or none) applies unchanged. The plan's file is never altered.
  --harqOldest=1  rank 2: DL HARQ retransmissions are served oldest first (largest HARQ timer = closest to the 16-slot
                  expiry; ties: fewer symbols first) instead of largest first.
  --laBusyT=x     rank 3: OLLA target first-transmission BLER x in busy sites (light sites keep 0.10). Development
                  sweep 0.2 / 0.3 on seeds 4-6 (labelled as chosen on development seeds).
  --rlcBuf=n      rank 4: RLC UM transmit buffer n bytes for every bearer (default 10240); 40960 ~ 300 ms of 1 Mbit/s.
Logging with --olla=1: <outPrefix>_load_5s.csv per site and 5 s window: mean connected vehicles, busy share,
  share of slots with DL demand, DL symbol utilisation in those slots, mean queued URLLC / eMBB bytes, URLLC-first
  override share (step 0: tells whether busy sites are overloaded on average or in bursts).
Writes .bak_b2 first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_b2UrllcFirst' in s: sys.exit('already patched')
if 'g_laCtrl' not in s: sys.exit('apply patch_la.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- busy cells serve URLLC first (patch_b2.py) */
static bool g_b2UrllcFirst = false, g_b2HarqOldest = false;
static double g_b2BusyT = 0.0; // 0 = off
static uint32_t g_b2RlcBuf = 0; // 0 = 5G-LENA default
static constexpr uint32_t LA_BUSY_N = 5;
static std::map<uint32_t, uint32_t> g_b2Veh;  // site -> connected vehicles (last tick)
static std::set<uint32_t> g_b2Busy;           // sites with >= LA_BUSY_N vehicles
struct B2Acc
{
    double veh = 0, busy = 0, ovr = 0, ticks = 0;          // per 100 ms tick
    double slots = 0, symAvail = 0, symUsed = 0, bu = 0, be = 0; // per DL scheduling call
};
static std::map<uint32_t, B2Acc> g_b2Acc;
static std::ofstream g_b2Log;
static const OodaPrb B2_URLLC_FIRST{0.75, 0.25, 0.0, false};
static const struct OodaPrb*
SplitFor(uint32_t site)
{
    if (g_b2UrllcFirst && g_b2Busy.count(site))
    {
        return &B2_URLLC_FIRST; // enforcer override in a busy site
    }
    const auto it = g_prb.find(site);
    return it == g_prb.end() ? nullptr : &it->second;
}

'''

reps = [
    # globals right after the split definitions (OodaPrb and g_prb exist there)
    ('static const uint8_t OODA_EMBB_5QI = 8; // NGBR_VIDEO_TCP_PREMIUM: the eMBB flow; every other data flow is URLLC\n',
     'static const uint8_t OODA_EMBB_5QI = 8; // NGBR_VIDEO_TCP_PREMIUM: the eMBB flow; every other data flow is URLLC\n' + GLOBALS),
    # LC byte split follows the override
    ('            const auto sh = g_prb.find(site);\n            if (r != gc->second.end() && sh != g_prb.end())\n            {\n'
     '                split = true;\n                g1 = r->second;\n                embbFirst = sh->second.embbFirst;\n',
     '            const OodaPrb* sh = SplitFor(site); // patch_b2.py: enforcer override or the plan\n'
     '            if (r != gc->second.end() && sh)\n            {\n'
     '                split = true;\n                g1 = r->second;\n                embbFirst = sh->embbFirst;\n'),
    # symbol split follows the override + load accounting
    ('        const auto sh = g_prb.find(SiteOfCell(cell));\n'
     '        if (sh == g_prb.end() || sh->second.urllc + sh->second.embb <= 0.0 || symAvail == 0)\n        {\n'
     '            return NrMacSchedulerTdmaQos::AssignDLRBG(symAvail, activeDl); // no split in this cell\n        }\n'
     '        const bool embbFirst = sh->second.embbFirst;\n'
     '        const double fShare = (embbFirst ? sh->second.embb : sh->second.urllc) / (sh->second.urllc + sh->second.embb);\n',
     '        const uint32_t b2Site = SiteOfCell(cell);\n'
     '        if (g_olla)\n        {\n'
     '            B2Acc& a = g_b2Acc[b2Site]; // step 0: load accounting\n            a.slots += 1;\n            a.symAvail += symAvail;\n'
     '            for (const auto& b : activeDl)\n            {\n                for (const auto& u : b.second)\n                {\n'
     '                    for (const auto& lcg : u.first->m_dlLCG)\n                    {\n'
     '                        for (const auto lcId : lcg.second->GetLCId())\n                        {\n'
     '                            const double x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);\n'
     '                            (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? a.be : a.bu) += x;\n'
     '                        }\n                    }\n                }\n            }\n        }\n'
     '        auto b2Used = [&](const BeamSymbolMap& r) {\n            if (g_olla)\n            {\n'
     '                for (const auto& x : r)\n                {\n                    g_b2Acc[b2Site].symUsed += x.second;\n                }\n            }\n            return r;\n        };\n'
     '        const OodaPrb* sh = SplitFor(b2Site);\n'
     '        if (!sh || sh->urllc + sh->embb <= 0.0 || symAvail == 0)\n        {\n'
     '            return b2Used(NrMacSchedulerTdmaQos::AssignDLRBG(symAvail, activeDl)); // no split in this cell\n        }\n'
     '        const bool embbFirst = sh->embbFirst;\n'
     '        const double fShare = (embbFirst ? sh->embb : sh->urllc) / (sh->urllc + sh->embb);\n'),
    ('            ret[b.first] = n;\n        }\n        return ret;\n    }\n',
     '            ret[b.first] = n;\n        }\n        return b2Used(ret);\n    }\n\n'
     '    void SortDlHarq(ActiveHarqMap* activeDlHarq) const override\n    {\n'
     '        if (!g_b2HarqOldest)\n        {\n            NrMacSchedulerTdmaQos::SortDlHarq(activeDlHarq); // 5G-LENA: largest first\n            return;\n        }\n'
     '        for (auto& it : *activeDlHarq) // patch_b2.py: oldest first (closest to expiry), then fewer symbols\n        {\n'
     '            std::stable_sort(it.second.begin(), it.second.end(), [](const HarqVectorIterator& a, const HarqVectorIterator& b) {\n'
     '                if (a->second.m_timer != b->second.m_timer)\n                {\n                    return a->second.m_timer > b->second.m_timer;\n                }\n'
     '                return a->second.m_dciElement->m_numSym < b->second.m_dciElement->m_numSym;\n            });\n        }\n    }\n'),
    # busy detector in the 100 ms link-adaptation tick
    ('    g_laKey.clear();\n',
     '    g_laKey.clear();\n    g_b2Veh.clear();\n'),
    ('        g_laKey[(static_cast<uint32_t>(cid) << 16) | rrc->GetRnti()] = i;\n',
     '        g_laKey[(static_cast<uint32_t>(cid) << 16) | rrc->GetRnti()] = i;\n'
     '        if (rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY)\n        {\n            g_b2Veh[SiteOfCell(cid)]++;\n        }\n'),
    ('    Simulator::Schedule(MilliSeconds(100), &LaTick);\n}\n',
     '    g_b2Busy.clear();\n'
     '    for (uint32_t st = 0; st < 12; ++st)\n    {\n        const uint32_t n = g_b2Veh.count(st) ? g_b2Veh[st] : 0;\n'
     '        if (n >= LA_BUSY_N)\n        {\n            g_b2Busy.insert(st);\n        }\n'
     '        B2Acc& a = g_b2Acc[st];\n        a.veh += n;\n        a.busy += n >= LA_BUSY_N ? 1 : 0;\n'
     '        a.ovr += (g_b2UrllcFirst && n >= LA_BUSY_N) ? 1 : 0;\n        a.ticks += 1;\n    }\n'
     '    Simulator::Schedule(MilliSeconds(100), &LaTick);\n}\n'),
    # load-aware target (rank 3); the controller of B1 (laCtrl) keeps its own rule
    ('    return it == g_laKey.end() ? -1.0 : g_laT[it->second]; // -1 = scheduler default (10 %)\n',
     '    if (g_b2BusyT > 0.0 && !g_laCtrl)\n    {\n'
     '        return g_b2Busy.count(SiteOfCell(cellId)) ? g_b2BusyT : LA_T_DEFAULT; // patch_b2.py rank 3\n    }\n'
     '    return it == g_laKey.end() ? -1.0 : g_laT[it->second]; // -1 = scheduler default (10 %)\n'),
    # window log
    ('static void\nLaDump(double ws)\n{\n    const double we = ws + WINDOW_SIZE;\n',
     'static void\nLaDump(double ws)\n{\n    const double we = ws + WINDOW_SIZE;\n'
     '    for (auto& [st, a] : g_b2Acc)\n    {\n        if (a.ticks > 0)\n        {\n'
     '            g_b2Log << st << "," << ws + g_tOffset << "," << we + g_tOffset << "," << a.veh / a.ticks << "," << a.busy / a.ticks << ","\n'
     '                    << a.slots / (WINDOW_SIZE * 1000.0) << "," << (a.symAvail > 0 ? a.symUsed / a.symAvail : 0.0) << ","\n'
     '                    << (a.slots > 0 ? a.bu / a.slots : 0.0) << "," << (a.slots > 0 ? a.be / a.slots : 0.0) << "," << a.ovr / a.ticks << "\\n";\n'
     '        }\n        a = B2Acc();\n    }\n'),
    # flags
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("urllcFirst", "1 = busy sites (>=5 vehicles) serve URLLC first, 3:1 (patch_b2.py; needs --olla=1)", g_b2UrllcFirst);\n'
     '    cmd.AddValue("harqOldest", "1 = DL HARQ retransmissions oldest first (patch_b2.py; needs --olla=1)", g_b2HarqOldest);\n'
     '    cmd.AddValue("laBusyT", "OLLA target BLER in busy sites, 0 = off (patch_b2.py; needs --olla=1)", g_b2BusyT);\n'
     '    cmd.AddValue("rlcBuf", "RLC UM transmit buffer bytes for every bearer, 0 = default 10240 (patch_b2.py)", g_b2RlcBuf);\n'
     '    cmd.AddValue("diag",'),
    ('    if (g_laCtrl && !g_olla)\n',
     '    if ((g_b2UrllcFirst || g_b2HarqOldest || g_b2BusyT > 0.0) && !g_olla)\n    {\n        NS_FATAL_ERROR("--urllcFirst/--harqOldest/--laBusyT need --olla=1");\n    }\n'
     '    if (g_b2RlcBuf > 0)\n    {\n        Config::SetDefault("ns3::NrRlcUm::MaxTxBufferSize", UintegerValue(g_b2RlcBuf));\n    }\n'
     '    if (g_laCtrl && !g_olla)\n'),
    ('        g_laLog.open(outPrefix + "_la_5s.csv");\n',
     '        g_laLog.open(outPrefix + "_la_5s.csv");\n'
     '        g_b2Log.open(outPrefix + "_load_5s.csv");\n'
     '        g_b2Log << std::fixed << std::setprecision(4) << "site,window_start,window_end,vehicles,busy_share,demand_slot_share,sym_util,urllc_queue_bytes,embb_queue_bytes,urllc_first_share\\n";\n'
     '        std::cout << "B2: urllcFirst " << g_b2UrllcFirst << ", harqOldest " << g_b2HarqOldest << ", busy target " << g_b2BusyT << ", rlcBuf " << g_b2RlcBuf << std::endl;\n'),
    ('        g_laLog.close();\n    }\n', '        g_laLog.close();\n        g_b2Log.close();\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_b2'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
