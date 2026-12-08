#!/usr/bin/env python3
"""Uplink diagnostics + UL OLLA switch. Scenario only. Apply after patch_tdd.py (and patch_ulolla_nr.py in contrib/nr).
usage:  python3 patch_uldiag.py scratch/indore-nr-12cell.cc   then ./ns3 build
--ulDiag=1  read-only: logs every uplink transport block the gNBs receive (5G-LENA trace RxPacketTraceGnb) and, per
            vehicle and 5 s window, its serving-cell RSRP from its measurement reports. Changes nothing in the run.
            <outPrefix>_ul_tb.csv      t,t_abs,site,vehicle_id,class,tb_bytes,mcs,rv,sinr_db,sinr_min_db,tbler,corrupt,n_rb,n_sym
            <outPrefix>_ul_veh_5s.csv  vehicle_id,class,window_start,window_end,serving_site,rsrp_serv_dbm,rsrp_best_nbr_dbm,
                                       ul_tb,ul_first,ul_first_fail,bler_first,mean_mcs_first,mean_sinr_first_db,
                                       min_sinr_first_db,mean_ul_olla_offset
--ulOlla=1  uplink OLLA (needs patch_ulolla_nr.py): same algorithm and parameters as the DL OLLA (target 0.1, +1 per NACK).
Writes .bak_uldiag first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_ulDiag' in s: sys.exit('already patched')
for need in ('g_vclass', 'g_laRsrp', 'tddPattern'):
    if need not in s: sys.exit(f'{need} missing: apply patch_la.py, patch_p1.py and patch_tdd.py first')

FUNCS = r'''/* ---------------------------------------------------------------- uplink diagnostics (patch_uldiag.py) */
static bool g_ulDiag = false; // --ulDiag=1
static bool g_ulOlla = false; // --ulOlla=1
static std::ofstream g_ulTbLog, g_ulVehLog;
static std::unordered_map<uint32_t, uint32_t> g_ulKey; // (cellId << 16 | rnti) -> vehicle
struct UlWin
{
    uint32_t tb = 0, first = 0, firstFail = 0, nRsrp = 0, nNbr = 0, nOff = 0;
    double mcs = 0.0, sinr = 0.0, sinrMin = 1e9, rsrp = 0.0, nbr = 0.0, off = 0.0;
    int site = -1;
};
static std::vector<UlWin> g_ulWin;

static const char*
UlClass(uint32_t i)
{
    static const char* C[3] = {"urllc", "embb", "mmtc"};
    return (i < g_vclass.size() && g_vclass[i] >= 0 && g_vclass[i] < 3) ? C[g_vclass[i]] : "all";
}

static int64_t
UlVehicle(uint16_t cellId, uint16_t rnti)
{
    const auto it = g_ulKey.find((static_cast<uint32_t>(cellId) << 16) | rnti);
    if (it != g_ulKey.end())
    {
        return it->second;
    }
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i) // context changed since the last tick (e.g. handover)
    {
        Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetRrc();
        if (rrc->GetRnti() == rnti && rrc->GetCellId() == cellId)
        {
            return i;
        }
    }
    return -1;
}

static void
UlTbTrace(RxPacketTraceParams q)
{
    if (!g_ulDiag)
    {
        return;
    }
    const int64_t v = UlVehicle(static_cast<uint16_t>(q.m_cellId), q.m_rnti);
    const double now = Simulator::Now().GetSeconds();
    const double sdb = 10.0 * std::log10(std::max(q.m_sinr, 1e-12));
    const double smin = 10.0 * std::log10(std::max(q.m_sinrMin, 1e-12));
    g_ulTbLog << now << "," << now + g_tOffset << "," << SiteOfCell(static_cast<uint16_t>(q.m_cellId)) << ","
              << (v >= 0 ? g_ctx.ids[v] : std::string()) << "," << (v >= 0 ? UlClass(v) : "") << "," << q.m_tbSize << ","
              << +q.m_mcs << "," << +q.m_rv << "," << sdb << "," << smin << "," << q.m_tbler << "," << (q.m_corrupt ? 1 : 0)
              << "," << q.m_rbAssignedNum << "," << +q.m_numSym << "\n";
    if (v >= 0 && static_cast<size_t>(v) < g_ulWin.size())
    {
        UlWin& w = g_ulWin[v];
        w.tb++;
        if (q.m_rv == 0)
        {
            w.first++;
            w.firstFail += q.m_corrupt ? 1 : 0;
            w.mcs += q.m_mcs;
            w.sinr += sdb;
            w.sinrMin = std::min(w.sinrMin, sdb);
        }
    }
}

static void
UlOllaLog(uint16_t cellId, uint16_t rnti, bool ack, double off)
{
    const auto it = g_ulKey.find((static_cast<uint32_t>(cellId) << 16) | rnti);
    if (it != g_ulKey.end() && it->second < g_ulWin.size())
    {
        g_ulWin[it->second].off += off;
        g_ulWin[it->second].nOff++;
    }
}

static void
UlDiagTick()
{
    const double now = Simulator::Now().GetSeconds();
    g_ulKey.clear();
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i)
    {
        Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetRrc();
        const uint16_t cid = rrc->GetCellId();
        g_ulKey[(static_cast<uint32_t>(cid) << 16) | rrc->GetRnti()] = i;
        if (i >= g_ulWin.size() || i >= g_laRsrp.size())
        {
            continue;
        }
        UlWin& w = g_ulWin[i];
        w.site = static_cast<int>(SiteOfCell(cid));
        const auto sv = g_laRsrp[i].find(cid);
        if (sv != g_laRsrp[i].end() && now - sv->second.second <= 0.5) // report at most 0.5 s old
        {
            w.rsrp += sv->second.first;
            w.nRsrp++;
            double best = -1e9;
            for (const auto& [c, r] : g_laRsrp[i])
            {
                if (c != cid && now - r.second <= 0.5)
                {
                    best = std::max(best, r.first);
                }
            }
            if (best > -1e8)
            {
                w.nbr += best;
                w.nNbr++;
            }
        }
    }
    Simulator::Schedule(MilliSeconds(100), &UlDiagTick);
}

static void
UlVehDump(double ws)
{
    const double we = ws + WINDOW_SIZE;
    for (uint32_t i = 0; i < g_ulWin.size(); ++i)
    {
        const UlWin& w = g_ulWin[i];
        if (w.tb > 0 || w.nRsrp > 0)
        {
            g_ulVehLog << g_ctx.ids[i] << "," << UlClass(i) << "," << ws + g_tOffset << "," << we + g_tOffset << "," << w.site << ",";
            if (w.nRsrp > 0) { g_ulVehLog << w.rsrp / w.nRsrp; }
            g_ulVehLog << ",";
            if (w.nNbr > 0) { g_ulVehLog << w.nbr / w.nNbr; }
            g_ulVehLog << "," << w.tb << "," << w.first << "," << w.firstFail << ",";
            if (w.first > 0)
            {
                g_ulVehLog << double(w.firstFail) / w.first << "," << w.mcs / w.first << "," << w.sinr / w.first << "," << w.sinrMin;
            }
            else
            {
                g_ulVehLog << ",,,";
            }
            g_ulVehLog << ",";
            if (w.nOff > 0) { g_ulVehLog << w.off / w.nOff; }
            g_ulVehLog << "\n";
        }
        g_ulWin[i] = UlWin();
    }
    Simulator::Schedule(Seconds(WINDOW_SIZE), &UlVehDump, we);
}

'''

reps = [
    ('static void\nDiagHarq(uint16_t cellId, uint16_t rnti, uint32_t tb, bool dl, uint8_t kind)\n',
     FUNCS + 'static void\nDiagHarq(uint16_t cellId, uint16_t rnti, uint32_t tb, bool dl, uint8_t kind)\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("ulDiag", "1 = uplink diagnostics, read-only: <outPrefix>_ul_tb.csv, _ul_veh_5s.csv (patch_uldiag.py)", g_ulDiag);\n'
     '    cmd.AddValue("ulOlla", "1 = uplink OLLA, same target/step as the DL OLLA (needs patch_ulolla_nr.py)", g_ulOlla);\n'
     '    cmd.AddValue("diag",'),
    ('    cmd.Parse(argc, argv);\n',
     '    cmd.Parse(argc, argv);\n'
     '    if (g_ulOlla)\n    {\n'
     '        Config::SetDefault("ns3::NrMacSchedulerNs3::UlOllaEnabled", BooleanValue(true)); // [NR-API] patch_ulolla_nr.py\n'
     '        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaTargetBler", DoubleValue(0.10));  // same as the DL OLLA\n    }\n'),
    ('    if (g_olla)\n    {\n        if (!radioTraces)\n',
     '    if (g_ulDiag || g_ulOlla)\n    {\n'
     '        if (!radioTraces)\n        {\n            NS_FATAL_ERROR("--ulDiag/--ulOlla need --radioTraces=1 (measurement reports)");\n        }\n'
     '        g_ulWin.assign(nUe, UlWin());\n'
     '        NrMacSchedulerNs3::s_ulOllaLog = &UlOllaLog;\n'
     '        Simulator::Schedule(Seconds(0.05), &UlDiagTick);\n'
     '    }\n'
     '    if (g_ulDiag)\n    {\n'
     '        g_ulTbLog.open(outPrefix + "_ul_tb.csv");\n'
     '        g_ulTbLog << std::fixed << std::setprecision(4)\n'
     '                  << "t,t_abs,site,vehicle_id,class,tb_bytes,mcs,rv,sinr_db,sinr_min_db,tbler,corrupt,n_rb,n_sym\\n";\n'
     '        g_ulVehLog.open(outPrefix + "_ul_veh_5s.csv");\n'
     '        g_ulVehLog << std::fixed << std::setprecision(4)\n'
     '                   << "vehicle_id,class,window_start,window_end,serving_site,rsrp_serv_dbm,rsrp_best_nbr_dbm,ul_tb,ul_first,"\n'
     '                      "ul_first_fail,bler_first,mean_mcs_first,mean_sinr_first_db,min_sinr_first_db,mean_ul_olla_offset\\n";\n'
     '        for (uint32_t k = 0; k < g_gnbPhy.size(); ++k)\n        {\n'
     '            g_gnbPhy[k]->GetSpectrumPhy()->TraceConnectWithoutContext("RxPacketTraceGnb", MakeCallback(&UlTbTrace)); // [NR-API]\n        }\n'
     '        Simulator::Schedule(Seconds(WINDOW_SIZE), &UlVehDump, 0.0);\n'
     '    }\n'
     '    std::cout << "uplink: diagnostics " << (g_ulDiag ? "ON" : "off") << ", UL OLLA " << (g_ulOlla ? "ON (target 0.1)" : "off") << "\\n";\n'
     '    if (g_olla)\n    {\n        if (!radioTraces)\n'),
    ('    Simulator::Run();\n',
     '    Simulator::Run();\n'
     '    NrMacSchedulerNs3::s_ulOllaLog = nullptr; // patch_uldiag.py\n'
     '    if (g_ulDiag)\n    {\n        g_ulDiag = false;\n        g_ulTbLog.close();\n        g_ulVehLog.close();\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_uldiag'); open(p, 'w').write(s)
print('patched', p, '- needs patch_ulolla_nr.py in contrib/nr; now: ./ns3 build')
