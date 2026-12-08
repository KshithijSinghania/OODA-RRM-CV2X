#!/usr/bin/env python3
"""Loss diagnostics, scenario side (step A). Read-only: with --diag=1 the run must give the same results as without
(check: <run>_class_5s.csv identical to a run without --diag). Needs patch_diag_nr.py in contrib/nr, --prioSched=1, --multiClass=1.
usage:  python3 patch_diag.py scratch/indore-nr-12cell.cc   then ./ns3 build
Outputs with --diag=1 (times: t = simulation s, t_abs = trajectory s):
  <run>_diag_lost.csv  every downlink URLLC / eMBB packet sent and not received, with its cause:
                       rlc_full (transmit buffer full), rlc_discard (discard timer), stranded (in the RLC buffer when the
                       entity was removed: handover or release), air_other (lost after leaving the RLC transmit buffer:
                       HARQ, in flight during handover, ...); plus serving site, SINR, priority marking, urgent flag at sending
  <run>_diag_sent.csv  per vehicle, class and 5 s window: sent, received, sent with priority marking, sent while urgent,
                       sent while urgent with priority marking
  <run>_diag_drop.csv  every RLC transmitter drop of any class/direction (also uplink), with reason
  <run>_diag_harq.csv  every HARQ process given up (NACK after last retransmission, or timer), per site and vehicle
  <run>_diag_ho.csv    handover start / end / failure per vehicle (UE side)
Writes .bak_diag first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_diag' in s: sys.exit('already patched')
for need in ('g_emIds', 'OodaSplitLc', 'class OodaSender'):
    if need not in s: sys.exit(f'{need} missing: apply the earlier patches first')

GLOBALS = r'''/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, --diag=1) */
static bool g_diag = false;
struct DiagFlow
{
    std::vector<float> t;    // send time per sequence number (-1 = not sent)
    std::vector<char> rx;    // received
    std::vector<char> prio;  // sent with priority marking (ToS 0xb8)
    std::vector<char> urg;   // sent while urgent (emergency vehicle or inside its alert zone)
    std::vector<int16_t> site;
    std::vector<float> sinr; // last DL control SINR of the vehicle at sending (dB)
};
static std::vector<std::array<DiagFlow, 2>> g_dg; // per vehicle: [0] URLLC DL (port 9000+i), [1] eMBB DL (port 10000+i)
static std::vector<char> g_dgUrgent;              // per vehicle, from UpdateRates
static std::vector<double> g_dgSinr;              // per vehicle, linear
static std::vector<uint32_t> g_dgEmbbN;           // per vehicle: eMBB packets handed to the socket (= next seq)
static std::map<std::tuple<uint32_t, int, uint32_t>, uint8_t> g_dgDrop; // (vehicle, class, seq) -> RLC drop reason
static std::ofstream g_dgDropLog, g_dgHarqLog, g_dgHoLog;
static void DiagSend(uint32_t ue, int cls, uint32_t seq, bool prio); // defined below

'''

FUNCS = r'''/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py) */
static void
DiagSend(uint32_t ue, int cls, uint32_t seq, bool prio)
{
    if (ue >= g_dg.size())
    {
        return;
    }
    DiagFlow& f = g_dg[ue][cls];
    if (seq >= f.t.size())
    {
        const size_t n = std::max<size_t>(seq + 1, f.t.size() * 2 + 64);
        f.t.resize(n, -1.0f);
        f.rx.resize(n, 0);
        f.prio.resize(n, 0);
        f.urg.resize(n, 0);
        f.site.resize(n, -1);
        f.sinr.resize(n, std::numeric_limits<float>::quiet_NaN());
    }
    f.t[seq] = static_cast<float>(Simulator::Now().GetSeconds());
    f.prio[seq] = prio ? 1 : 0;
    f.urg[seq] = ue < g_dgUrgent.size() ? g_dgUrgent[ue] : 0;
    f.site[seq] = static_cast<int16_t>(ServingSite(ue));
    f.sinr[seq] = (ue < g_dgSinr.size() && g_dgSinr[ue] > 0.0) ? static_cast<float>(10.0 * std::log10(g_dgSinr[ue]))
                                                              : std::numeric_limits<float>::quiet_NaN();
}

static void
DiagEmbbTx(uint32_t ue, Ptr<const Packet> p)
{
    // UdpClient traces before adding its SeqTs header; its sequence number = packets handed over before this one
    if (ue < g_dgEmbbN.size())
    {
        DiagSend(ue, 1, g_dgEmbbN[ue]++, false);
    }
}

static void
DiagRx(uint32_t ue, int cls, Ptr<const Packet> p)
{
    if (p->GetSize() < 12 || ue >= g_dg.size())
    {
        return;
    }
    SeqTsHeader h;
    p->PeekHeader(h);
    DiagFlow& f = g_dg[ue][cls];
    if (h.GetSeq() < f.rx.size())
    {
        f.rx[h.GetSeq()] = 1;
    }
}

static void
DiagRlcDrop(Ptr<const Packet> p, uint8_t reason)
{
    const double now = Simulator::Now().GetSeconds();
    std::string vid, cls = "unparsed", dir;
    int64_t seq = -1;
    if (p->GetSize() >= 2 + 20 + 8 + 12)
    {
        Ptr<Packet> c = p->Copy();
        NrPdcpHeader ph;
        Ipv4Header ip;
        UdpHeader u;
        c->RemoveHeader(ph);
        c->RemoveHeader(ip);
        if (ip.GetProtocol() == 17 && c->GetSize() >= 8 + 12)
        {
            c->RemoveHeader(u);
            const uint16_t port = u.GetDestinationPort();
            int k = -1;
            uint32_t ue = 0;
            if (port >= 9000 && port < 13000 && (port % 1000) < g_ctx.ids.size())
            {
                k = port / 1000 - 9;
                ue = port % 1000;
            }
            if (k >= 0)
            {
                static const char* CL[4] = {"urllc", "embb", "mmtc", "urllc"};
                static const char* DR[4] = {"dl", "dl", "ul", "ul"};
                SeqTsHeader h;
                c->PeekHeader(h);
                seq = h.GetSeq();
                vid = g_ctx.ids[ue];
                cls = CL[k];
                dir = DR[k];
                if (k <= 1)
                {
                    g_dgDrop.emplace(std::make_tuple(ue, k, static_cast<uint32_t>(seq)), reason);
                }
            }
        }
    }
    static const char* RS[3] = {"rlc_full", "rlc_discard", "stranded"};
    g_dgDropLog << now << "," << now + g_tOffset << "," << vid << "," << cls << "," << dir << "," << seq << ","
                << (reason < 3 ? RS[reason] : "?") << "," << p->GetSize() << "\n";
}

static void
DiagHarq(uint16_t cellId, uint16_t rnti, uint32_t tb, bool dl, uint8_t kind)
{
    std::string vid;
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i)
    {
        Ptr<NrUeNetDevice> d = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i));
        if (d->GetRrc()->GetRnti() == rnti && d->GetRrc()->GetCellId() == cellId)
        {
            vid = g_ctx.ids[i];
            break;
        }
    }
    const double now = Simulator::Now().GetSeconds();
    g_dgHarqLog << now << "," << now + g_tOffset << "," << SiteOfCell(cellId) << "," << vid << "," << (dl ? "dl" : "ul") << ","
                << tb << "," << (kind == 0 ? "max_retx" : "expired") << "\n";
}

static void
DiagHoStart(uint32_t i, uint64_t imsi, uint16_t cellId, uint16_t rnti, uint16_t target)
{
    const double now = Simulator::Now().GetSeconds();
    g_dgHoLog << now << "," << now + g_tOffset << "," << g_ctx.ids[i] << ",start," << SiteOfCell(cellId) << "," << SiteOfCell(target) << "\n";
}

static void
DiagHoEnd(uint32_t i, std::string ev, uint64_t imsi, uint16_t cellId, uint16_t rnti)
{
    const double now = Simulator::Now().GetSeconds();
    g_dgHoLog << now << "," << now + g_tOffset << "," << g_ctx.ids[i] << "," << ev << "," << SiteOfCell(cellId) << ",\n";
}

static void
DiagWrite(const std::string& prefix)
{
    static const char* CL[2] = {"urllc", "embb"};
    static const char* CA[4] = {"rlc_full", "rlc_discard", "stranded", "air_other"};
    std::ofstream lo(prefix + "_diag_lost.csv"), se(prefix + "_diag_sent.csv");
    lo << std::fixed << std::setprecision(4) << "vehicle_id,class,seq,t,t_abs,cause,site,sinr_db,prio,urgent\n";
    se << std::fixed << std::setprecision(1)
       << "vehicle_id,class,window_start,window_end,sent,received,sent_prio,sent_urgent,sent_urgent_prio\n";
    uint64_t tot[2][5] = {};
    for (uint32_t i = 0; i < g_dg.size(); ++i)
    {
        for (int k = 0; k < 2; ++k)
        {
            const DiagFlow& f = g_dg[i][k];
            std::map<int, std::array<uint32_t, 5>> win;
            for (uint32_t q = 0; q < f.t.size(); ++q)
            {
                if (f.t[q] < 0.0f)
                {
                    continue;
                }
                auto& w = win[static_cast<int>(f.t[q] / WINDOW_SIZE)];
                w[0]++;
                w[1] += f.rx[q];
                w[2] += f.prio[q];
                w[3] += f.urg[q];
                w[4] += f.urg[q] && f.prio[q];
                tot[k][4]++;
                if (f.rx[q])
                {
                    continue;
                }
                const auto d = g_dgDrop.find(std::make_tuple(i, k, q));
                const int cause = d == g_dgDrop.end() ? 3 : d->second;
                tot[k][cause]++;
                lo << g_ctx.ids[i] << "," << CL[k] << "," << q << "," << f.t[q] << "," << f.t[q] + g_tOffset << "," << CA[cause] << ","
                   << f.site[q] << "," << f.sinr[q] << "," << int(f.prio[q]) << "," << int(f.urg[q]) << "\n";
            }
            for (const auto& [wi, w] : win)
            {
                se << g_ctx.ids[i] << "," << CL[k] << "," << wi * WINDOW_SIZE + g_tOffset << "," << (wi + 1) * WINDOW_SIZE + g_tOffset << ","
                   << w[0] << "," << w[1] << "," << w[2] << "," << w[3] << "," << w[4] << "\n";
            }
        }
    }
    for (int k = 0; k < 2; ++k)
    {
        std::cout << "diag " << CL[k] << " DL: sent " << tot[k][4] << ", lost: rlc_full " << tot[k][0] << ", rlc_discard " << tot[k][1]
                  << ", stranded " << tot[k][2] << ", air_other " << tot[k][3] << " (whole run, incl. warm-up and end)\n";
    }
}

'''

reps = [
    ('#include "ns3/nr-mac-scheduler-ue-info.h"\n',
     '#include "ns3/nr-mac-scheduler-ue-info.h"\n#include "ns3/nr-pdcp-header.h"\n#include "ns3/nr-rlc.h"\n#include "ns3/nr-mac-scheduler-ns3.h"\n'
     '#include "ns3/seq-ts-header.h"\n#include "ns3/udp-header.h"\n#include "ns3/ipv4-header.h"\n#include "ns3/udp-server.h"\n#include "ns3/udp-client.h"\n#include <tuple>\n'),
    ('/* ---------------------------------------------------------------- emergency priority bearer (patch_prio.py) */\n',
     GLOBALS + '/* ---------------------------------------------------------------- emergency priority bearer (patch_prio.py) */\n'),
    ('    uint64_t m_prioPkts = 0;\n', '    uint64_t m_prioPkts = 0;\n    uint32_t m_dgUe = std::numeric_limits<uint32_t>::max(); // vehicle index (patch_diag.py)\n'),
    ('        SeqTsHeader h;\n        h.SetSeq(m_seq++);\n',
     '        SeqTsHeader h;\n        if (g_diag && m_dgUe != std::numeric_limits<uint32_t>::max())\n        {\n'
     '            DiagSend(m_dgUe, 0, m_seq, m_prio);\n        }\n        h.SetSeq(m_seq++);\n'),
    ('            c.snd->SetPrio(g_prioOn && urgent && g_prioCells.count(ServingSite(c.ue)) > 0);\n',
     '            c.snd->SetPrio(g_prioOn && urgent && g_prioCells.count(ServingSite(c.ue)) > 0);\n'
     '            if (c.ue < g_dgUrgent.size())\n            {\n                g_dgUrgent[c.ue] = urgent ? 1 : 0;\n            }\n'),
    ('        w.sinrSum += sinr;\n        w.n++;\n',
     '        w.sinrSum += sinr;\n        w.n++;\n        if (idx < g_dgSinr.size())\n        {\n            g_dgSinr[idx] = sinr;\n        }\n'),
    ('/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */\nstatic uint32_t\nSiteOfCell(uint16_t cell)\n{\n    const auto it = g_ctx.cellToSite.find(cell);\n    return it == g_ctx.cellToSite.end() ? 999 : it->second;\n}\n',
     '/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */\nstatic uint32_t\nSiteOfCell(uint16_t cell)\n{\n    const auto it = g_ctx.cellToSite.find(cell);\n    return it == g_ctx.cellToSite.end() ? 999 : it->second;\n}\n\n' + FUNCS),
    ('    cmd.AddValue("nbrLog",',
     '    cmd.AddValue("diag", "1 = loss diagnostics: <outPrefix>_diag_*.csv (patch_diag.py; read-only)", g_diag);\n    cmd.AddValue("nbrLog",'),
    ('    g_ueWin.assign(nUe, UeWin());\n',
     '    g_ueWin.assign(nUe, UeWin());\n    g_dg.assign(nUe, {});\n    g_dgUrgent.assign(nUe, 0);\n    g_dgSinr.assign(nUe, 0.0);\n    g_dgEmbbN.assign(nUe, 0);\n'),
    ('    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n',
     '    if (g_diag)\n    {\n'
     '        if (!prioSched || !g_mc)\n        {\n            NS_FATAL_ERROR("--diag=1 needs --prioSched=1 and --multiClass=1");\n        }\n'
     '        g_dgDropLog.open(outPrefix + "_diag_drop.csv");\n        g_dgDropLog << std::fixed << std::setprecision(4) << "t,t_abs,vehicle_id,class,dir,seq,reason,bytes\\n";\n'
     '        g_dgHarqLog.open(outPrefix + "_diag_harq.csv");\n        g_dgHarqLog << std::fixed << std::setprecision(4) << "t,t_abs,site,vehicle_id,dir,tb_bytes,kind\\n";\n'
     '        g_dgHoLog.open(outPrefix + "_diag_ho.csv");\n        g_dgHoLog << std::fixed << std::setprecision(4) << "t,t_abs,vehicle_id,event,site,target_site\\n";\n'
     '        NrRlc::s_diagDrop = &DiagRlcDrop;\n        NrMacSchedulerNs3::s_diagHarq = &DiagHarq;\n'
     '        for (uint32_t i = 0; i < nUe; ++i)\n        {\n'
     '            Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(ueDevs.Get(i))->GetRrc();\n'
     '            rrc->TraceConnectWithoutContext("HandoverStart", MakeBoundCallback(&DiagHoStart, i));\n'
     '            rrc->TraceConnectWithoutContext("HandoverEndOk", MakeBoundCallback(&DiagHoEnd, i, std::string("end_ok")));\n'
     '            rrc->TraceConnectWithoutContext("HandoverEndError", MakeBoundCallback(&DiagHoEnd, i, std::string("end_error")));\n'
     '        }\n    }\n\n'
     '    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n'),
    ('        sa.Stop(Seconds(simEnd));\n',
     '        sa.Stop(Seconds(simEnd));\n        if (g_diag)\n        {\n'
     '            sa.Get(0)->TraceConnectWithoutContext("Rx", MakeBoundCallback(&DiagRx, i, 0));\n        }\n'),
    ('                g_snd[i] = snd;\n', '                g_snd[i] = snd;\n                snd->m_dgUe = i;\n'),
    ('                    a1.Stop(Seconds(simEnd));\n                    UdpClientHelper ec(',
     '                    a1.Stop(Seconds(simEnd));\n                    if (g_diag)\n                    {\n'
     '                        a1.Get(0)->TraceConnectWithoutContext("Rx", MakeBoundCallback(&DiagRx, i, 1));\n                    }\n'
     '                    UdpClientHelper ec('),
    ('                    a2.Stop(Seconds(t1));\n                }\n                for (int u = 0;',
     '                    a2.Stop(Seconds(t1));\n                    if (g_diag)\n                    {\n'
     '                        a2.Get(0)->TraceConnectWithoutContext("Tx", MakeBoundCallback(&DiagEmbbTx, i));\n                    }\n'
     '                }\n                for (int u = 0;'),
    ('    Simulator::Run();\n',
     '    Simulator::Run();\n    if (g_diag)\n    {\n        NrRlc::s_diagDrop = nullptr; // entities disposed from here on are the end of the run, not losses\n'
     '        NrMacSchedulerNs3::s_diagHarq = nullptr;\n        g_dgDropLog.close();\n        g_dgHarqLog.close();\n        g_dgHoLog.close();\n'
     '        DiagWrite(outPrefix);\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_diag'); open(p, 'w').write(s)
print('patched', p, '- needs patch_diag_nr.py in contrib/nr; now: ./ns3 build')
