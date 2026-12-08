#!/usr/bin/env python3
"""Multi-class traffic and vehicle transmit power for indore-nr-12cell.cc
(apply AFTER patch_ctrl_loop.py, patch_ctrl_live.py and patch_prio.py).
usage:  python3 patch_mc.py scratch/indore-nr-12cell.cc      (writes .bak_mc first)   then ./ns3 build

--multiClass=1 adds, for every vehicle and only while it is on the road:
    URLLC downlink : the existing safety/alert flow (port 9000+i), unchanged (rate 100/150/200 pkt/s, 512 B)
    eMBB  downlink : maps/video, --embbRate bit/s (default 1e6) in --embbPkt byte packets (default 1200), port 10000+i
    mMTC  uplink   : sensor reports, --mmtcRate pkt/s (default 10) of --mmtcPkt bytes (default 200), port 11000+i
    URLLC uplink   : status messages (CAM-like), --camRate pkt/s (default 10) of --camPkt bytes (default 300), port 12000+i
  The existing outputs (_ns3_5s.csv, _cells_5s.csv, req_*) keep measuring ONLY the URLLC downlink flow, exactly as before, so
  the agents' inputs and all earlier metrics keep their meaning. Every class is reported in <outPrefix>_class_5s.csv.
--uePowCtrl=1 (needs --ctrlDir): the controller may write uepow_KKKK.csv ('site,dbm' lines) next to resp_KKKK.csv; every 100 ms
  each vehicle's transmit power is set to the value of its serving site (sites never listed: the vehicle's default power).
Without the two options the scenario is exactly as before."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_mc' in s: sys.exit('already patched')
if 'OodaSender' not in s: sys.exit('apply patch_prio.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- multi-class traffic + vehicle power (patch_mc.py) */
static bool g_mc = false;                  // --multiClass=1
static std::ofstream g_cls;                // <outPrefix>_class_5s.csv
static bool g_uePowOn = false;             // --uePowCtrl=1
static std::map<uint32_t, double> g_uePow; // site -> vehicle transmit power (dBm), from uepow_KKKK.csv
static std::vector<double> g_ueCur;
static double g_ueDefault = 23.0;

'''

APPLY = r'''static void
ApplyUePower(Time period)
{
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN() && i < g_ueCur.size(); ++i)
    {
        const auto it = g_uePow.find(ServingSite(i));
        const double pw = it == g_uePow.end() ? g_ueDefault : it->second;
        if (std::fabs(pw - g_ueCur[i]) > 1e-9)
        {
            DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetPhy(0)->SetTxPower(pw); // [NR-API]
            g_ueCur[i] = pw;
        }
    }
    Simulator::Schedule(period, &ApplyUePower, period);
}

static void
DumpWindow(double ws, double we)
{'''

CLASSPASS = r'''    if (g_mc)
    {
        static std::map<FlowId, std::array<double, 5>> prevCls; // txP, rxP, txB, rxB, delaySum
        for (const auto& kv : g_ctx.monitor->GetFlowStats())
        {
            Ipv4FlowClassifier::FiveTuple t = g_ctx.classifier->FindFlow(kv.first);
            uint32_t i = 0;
            std::string cls, dir;
            if (t.sourceAddress == g_ctx.remoteHost && ipToUe.count(t.destinationAddress))
            {
                i = ipToUe[t.destinationAddress];
                if (t.destinationPort == 9000 + i)
                {
                    cls = "urllc";
                    dir = "dl";
                }
                else if (t.destinationPort == 10000 + i)
                {
                    cls = "embb";
                    dir = "dl";
                }
                else
                {
                    continue;
                }
            }
            else if (t.destinationAddress == g_ctx.remoteHost && ipToUe.count(t.sourceAddress))
            {
                i = ipToUe[t.sourceAddress];
                if (t.destinationPort == 11000 + i)
                {
                    cls = "mmtc";
                    dir = "ul";
                }
                else if (t.destinationPort == 12000 + i)
                {
                    cls = "urllc";
                    dir = "ul";
                }
                else
                {
                    continue;
                }
            }
            else
            {
                continue;
            }
            const FlowMonitor::FlowStats& fs = kv.second;
            auto& pv = prevCls[kv.first];
            const double txP = fs.txPackets - pv[0], rxP = fs.rxPackets - pv[1], rxB = fs.rxBytes - pv[3];
            const double dly = fs.delaySum.GetSeconds() - pv[4];
            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds()};
            if (txP <= 0)
            {
                continue;
            }
            const double lost = txP > rxP ? txP - rxP : 0.0;
            g_cls << g_ctx.ids[i] << "," << ws + g_tOffset << "," << we + g_tOffset << "," << cls << "," << dir << "," << txP << ","
                  << rxP << "," << lost << "," << 100.0 * lost / txP << "," << (rxP > 0 ? 1000.0 * dly / rxP : 0.0) << ","
                  << rxB * 8.0 / (we - ws) / 1e6 << "," << ServingSite(i) << "," << (we <= g_warmup ? 1 : 0) << "\n";
        }
    }
    std::ostringstream ueReq; // per-vehicle lines for the controller
'''

TRAFFIC = r'''                    g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, ids[i] == ambId});
                }
            }
            if (g_mc)
            {
                const double t1 = tr.back().t;
                { // eMBB downlink (maps / video)
                    UdpServerHelper es(10000 + i);
                    ApplicationContainer a1 = es.Install(ueNodes.Get(i));
                    a1.Start(Seconds(0.5));
                    a1.Stop(Seconds(simEnd));
                    UdpClientHelper ec(ueIf.GetAddress(i), 10000 + i);
                    ec.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));
                    ec.SetAttribute("Interval", TimeValue(Seconds(embbPkt * 8.0 / embbRate)));
                    ec.SetAttribute("PacketSize", UintegerValue(embbPkt));
                    ApplicationContainer a2 = ec.Install(remoteHost);
                    a2.Start(Seconds(caStart + 0.0003));
                    a2.Stop(Seconds(t1));
                }
                for (int u = 0; u < 2; ++u) // uplink: mMTC sensor reports, URLLC status messages
                {
                    const uint16_t prt = (u == 0 ? 11000 : 12000) + i;
                    const uint32_t sz = u == 0 ? mmtcPkt : camPkt;
                    const double rate = u == 0 ? mmtcRate : camRate;
                    UdpServerHelper us(prt);
                    ApplicationContainer a1 = us.Install(remoteHost);
                    a1.Start(Seconds(0.5));
                    a1.Stop(Seconds(simEnd));
                    UdpClientHelper uc(inetIf.GetAddress(1), prt);
                    uc.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));
                    uc.SetAttribute("Interval", TimeValue(Seconds(1.0 / rate)));
                    uc.SetAttribute("PacketSize", UintegerValue(sz));
                    ApplicationContainer a2 = uc.Install(ueNodes.Get(i));
                    a2.Start(Seconds(caStart + 0.0006 + 0.0003 * u));
                    a2.Stop(Seconds(t1));
                }
            }
        }
    }
'''

reps = [
    ('#include <map>\n', '#include <array>\n#include <map>\n'),
    ('/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n',
     GLOBALS + '/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n'),
    ('static void\nDumpWindow(double ws, double we)\n{', APPLY),
    ('    std::ostringstream ueReq; // per-vehicle lines for the controller\n', CLASSPASS),
    ('''        const uint32_t i = ipToUe[t.destinationAddress];
''', '''        const uint32_t i = ipToUe[t.destinationAddress];
        if (g_mc && t.destinationPort != 9000 + i)
        {
            continue; // other classes are reported in _class_5s.csv; this file keeps the URLLC downlink flow
        }
'''),
    ('''                    g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, ids[i] == ambId});
                }
            }
        }
    }
''', TRAFFIC),
    ('            if (g_prioOn)\n            {\n                char pb[64];',
     '''            if (g_uePowOn)
            {
                char ub[64];
                std::snprintf(ub, sizeof(ub), "uepow_%04u.csv", k);
                std::ifstream uin(CtrlPath(ub)); // written by the controller before resp_k; missing = keep
                std::string ul;
                std::getline(uin, ul); // header
                while (std::getline(uin, ul))
                {
                    if (!ul.empty() && ul.back() == '\\r')
                    {
                        ul.pop_back();
                    }
                    const auto c = ul.find(',');
                    if (c != std::string::npos)
                    {
                        g_uePow[(uint32_t)std::stoul(ul.substr(0, c))] = std::stod(ul.substr(c + 1));
                    }
                }
            }
            if (g_prioOn)
            {
                char pb[64];'''),
    ('    bool prioSched = false;\n',
     '    bool prioSched = false;\n    bool multiClass = false, uePowCtrl = false;\n'
     '    double embbRate = 1e6, mmtcRate = 10.0, camRate = 10.0;\n    uint32_t embbPkt = 1200, mmtcPkt = 200, camPkt = 300;\n'),
    ('    cmd.AddValue("prioSched",',
     '    cmd.AddValue("multiClass", "1 = add eMBB downlink, mMTC uplink and URLLC uplink flows per vehicle", multiClass);\n'
     '    cmd.AddValue("embbRate", "eMBB downlink bit/s per vehicle", embbRate);\n'
     '    cmd.AddValue("embbPkt", "eMBB packet bytes", embbPkt);\n'
     '    cmd.AddValue("mmtcRate", "mMTC uplink packets/s per vehicle", mmtcRate);\n'
     '    cmd.AddValue("mmtcPkt", "mMTC packet bytes", mmtcPkt);\n'
     '    cmd.AddValue("camRate", "URLLC uplink packets/s per vehicle", camRate);\n'
     '    cmd.AddValue("camPkt", "URLLC uplink packet bytes", camPkt);\n'
     '    cmd.AddValue("uePowCtrl", "1 = vehicle transmit power per serving site from uepow_KKKK.csv", uePowCtrl);\n'
     '    cmd.AddValue("prioSched",'),
    ('    N_SITES = std::max(1u, std::min(N_SITES, 12u));\n',
     '    N_SITES = std::max(1u, std::min(N_SITES, 12u));\n    g_mc = multiClass;\n    g_uePowOn = uePowCtrl;\n'),
    ('    g_ctx.ueDevs = ueDevs;\n',
     '''    g_ctx.ueDevs = ueDevs;
    if (g_mc)
    {
        std::cout << "multi-class traffic ON: eMBB DL " << embbRate / 1e6 << " Mbit/s, mMTC UL " << mmtcRate << " pkt/s x " << mmtcPkt
                  << " B, URLLC UL " << camRate << " pkt/s x " << camPkt << " B per vehicle\\n";
    }
    if (g_uePowOn)
    {
        Ptr<NrUePhy> ph0 = DynamicCast<NrUeNetDevice>(ueDevs.Get(0))->GetPhy(0);
        g_ueDefault = ph0->GetTxPower(); // [NR-API]
        g_ueCur.assign(nUe, g_ueDefault);
        BooleanValue pc;
        ph0->GetAttribute("EnableUplinkPowerControl", pc);
        std::cout << "vehicle power control ON: default vehicle TxPower " << g_ueDefault << " dBm, 5G-LENA uplink power control "
                  << (pc.Get() ? "on (TxPower acts as the maximum)" : "off") << "\\n";
        Simulator::Schedule(Seconds(1.0), &ApplyUePower, MilliSeconds(100));
    }
'''),
    ('    g_ctx.cell.open(outPrefix + "_cells_5s.csv");\n',
     '''    g_ctx.cell.open(outPrefix + "_cells_5s.csv");
    if (g_mc)
    {
        g_cls.open(outPrefix + "_class_5s.csv");
        g_cls << std::fixed << std::setprecision(6)
              << "vehicle_id,window_start,window_end,class,dir,tx_packets,rx_packets,lost_packets,packet_loss_percent,mean_delay_ms,"
                 "throughput_mbps,serving_cell,warmup\\n";
    }
'''),
    ('    g_ctx.cell.close();\n', '    g_ctx.cell.close();\n    if (g_mc)\n    {\n        g_cls.close();\n    }\n'),
    ('(g_prioOn ? ", priority cells " + std::to_string(g_prioCells.size()) : std::string())',
     '(g_prioOn ? ", priority cells " + std::to_string(g_prioCells.size()) : std::string()) << (g_uePowOn ? ", vehicle-power sites " + std::to_string(g_uePow.size()) : std::string())'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_mc'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
