#!/usr/bin/env python3
"""Scenario profile P1 (proposal-aligned traffic, section 2.1) + numerology flag. Scenario only. Apply after patch_b2.py.
usage:  python3 patch_p1.py scratch/indore-nr-12cell.cc   then ./ns3 build
--profile=0 (default) = P0, everything exactly as before (checked by the 10 s comparison).
--profile=1 = P1 (needs --prioSched=1 --multiClass=1); each vehicle has ONE traffic class:
   class = 0 URLLC / 1 eMBB / 2 mMTC by FNV-1a hash of the vehicle id modulo 3 (equal thirds, the same in every arm);
   emergency vehicles (--emergencyIds) are always URLLC.
   URLLC vehicles: DL traffic-management commands, aperiodic (TR 37.885: gap = T/2 + Exp(mean T/2), T = 1/--packetRate),
                   size --packetSize; UL status messages (port 12000+i, --camPkt at --camRate).
   eMBB vehicles : DL software update / HD map stream (port 10000+i, --embbRate, --embbPkt);
                   UL cooperative perception (port 13000+i, --percPkt at --percRate; TS 22.186 R.5.4-001: 1600 B, 10/s).
   mMTC vehicles : UL sensor reports (port 11000+i, --mmtcPkt at --mmtcRate).
   Alerts around emergency vehicles (alert/ambulance rates) are event traffic: any vehicle in the zone receives them.
--numerology=N  gNB numerology (default 0 = as before).
Run P1 with e.g. --profile=1 --numerology=1 --frequency=5.89e9 --bandwidth=30e6 --packetRate=50 --packetSize=300.
Writes .bak_p1 first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_profile' in s: sys.exit('already patched')
if 'g_b2UrllcFirst' not in s: sys.exit('apply patch_b2.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- scenario profile P1 (patch_p1.py) */
static int g_profile = 0;           // 0 = P0 (all classes per vehicle), 1 = P1 (one class per vehicle)
static std::vector<int> g_vclass;   // P1: per vehicle 0 URLLC, 1 eMBB, 2 mMTC
static uint32_t
Fnv1a(const std::string& s)
{
    uint32_t h = 2166136261u;
    for (unsigned char c : s)
    {
        h = (h ^ c) * 16777619u;
    }
    return h;
}

'''

reps = [
    ('class OodaSender : public Application\n', GLOBALS + 'class OodaSender : public Application\n'),
    ('    void SetInterval(Time t)\n    {\n        m_interval = t;\n    }\n',
     '    void SetInterval(Time t)\n    {\n        m_interval = t;\n'
     '        if (g_profile == 1 && m_ev.IsPending() && Simulator::GetDelayLeft(m_ev) > t) // P1: a silent sender wakes up at once\n'
     '        {\n            Simulator::Cancel(m_ev);\n            m_ev = Simulator::Schedule(t, &OodaSender::Send, this);\n        }\n    }\n'
     '    void SetAperiodic(bool on)\n    {\n        m_aper = on;\n        if (on && !m_exp)\n        {\n            m_exp = CreateObject<ExponentialRandomVariable>();\n        }\n    }\n'),
    ('        m_ev = Simulator::Schedule(Seconds(0.0), &OodaSender::Send, this);\n',
     '        m_ev = Simulator::Schedule(m_interval >= Seconds(1e5) ? m_interval : Seconds(0.0), &OodaSender::Send, this);\n'),
    ('        m_ev = Simulator::Schedule(m_interval, &OodaSender::Send, this);\n',
     '        Time gap = m_interval;\n'
     '        if (m_aper && m_interval < Seconds(1e5)) // TR 37.885 aperiodic: T/2 + exponential with mean T/2\n        {\n'
     '            gap = m_interval / 2 + Seconds(m_exp->GetValue(m_interval.GetSeconds() / 2.0, 0.0));\n        }\n'
     '        m_ev = Simulator::Schedule(gap, &OodaSender::Send, this);\n'),
    ('    bool m_prio = false;\n};\n',
     '    bool m_prio = false;\n    bool m_aper = false;\n    Ptr<ExponentialRandomVariable> m_exp;\n};\n'),
    # UpdateRates: base rate only for URLLC vehicles in P1
    ('        double rate = g_baseRate;\n        bool urgent = false; // emergency vehicle, or a vehicle inside the alert zone of any emergency vehicle\n',
     '        double rate = (g_profile == 1 && c.ue < g_vclass.size() && g_vclass[c.ue] != 0) ? 0.0 : g_baseRate; // P1: only URLLC vehicles\n'
     '        bool urgent = false; // emergency vehicle, or a vehicle inside the alert zone of any emergency vehicle\n'),
    ('            c.snd->SetInterval(Seconds(1.0 / rate));\n',
     '            c.snd->SetInterval(rate > 0.0 ? Seconds(1.0 / rate) : Seconds(1e6)); // 1e6 s = silent (P1)\n'),
    # flow classification: eMBB uplink perception
    ('                else if (t.destinationPort == 12000 + i)\n                {\n                    cls = "urllc";\n                    dir = "ul";\n                }\n',
     '                else if (t.destinationPort == 12000 + i)\n                {\n                    cls = "urllc";\n                    dir = "ul";\n                }\n'
     '                else if (t.destinationPort == 13000 + i)\n                {\n                    cls = "embb";\n                    dir = "ul";\n                }\n'),
    # numerology
    ('    nrHelper->SetGnbPhyAttribute("Numerology", UintegerValue(0));\n',
     '    nrHelper->SetGnbPhyAttribute("Numerology", UintegerValue(numerology)); // patch_p1.py (default 0)\n'),
    ('    uint32_t embbPkt = 1200, mmtcPkt = 200, camPkt = 300;\n',
     '    uint32_t embbPkt = 1200, mmtcPkt = 200, camPkt = 300;\n    uint32_t numerology = 0, percPkt = 1600;\n    double percRate = 10.0;\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("profile", "0 = P0 (every vehicle all classes), 1 = P1 (one class per vehicle; patch_p1.py)", g_profile);\n'
     '    cmd.AddValue("numerology", "gNB numerology (default 0)", numerology);\n'
     '    cmd.AddValue("percPkt", "P1 eMBB uplink perception packet bytes", percPkt);\n'
     '    cmd.AddValue("percRate", "P1 eMBB uplink perception packets/s", percRate);\n'
     '    cmd.AddValue("diag",'),
    # class assignment before traffic
    ('    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n    const double interval = 1.0 / packetRate;\n',
     '    if (g_profile == 1)\n    {\n'
     '        if (!prioSched || !g_mc)\n        {\n            NS_FATAL_ERROR("--profile=1 needs --prioSched=1 and --multiClass=1");\n        }\n'
     '        g_vclass.assign(nUe, 0);\n        uint32_t nc[3] = {0, 0, 0};\n'
     '        for (uint32_t i = 0; i < nUe; ++i)\n        {\n'
     '            g_vclass[i] = g_emIds.count(ids[i]) ? 0 : static_cast<int>(Fnv1a(ids[i]) % 3);\n            nc[g_vclass[i]]++;\n        }\n'
     '        std::cout << "profile P1: one class per vehicle: URLLC " << nc[0] << ", eMBB " << nc[1] << ", mMTC " << nc[2]\n'
     '                  << " (numerology " << numerology << ", bandwidth " << bw / 1e6 << " MHz, carrier " << freq / 1e9 << " GHz)" << std::endl;\n'
     '    }\n'
     '    /* traffic: UDP downlink, only while the vehicle exists in SUMO */\n    const double interval = 1.0 / packetRate;\n'),
    ('                snd->Setup(InetSocketAddress(ueIf.GetAddress(i), port), packetSize, Seconds(interval));\n',
     '                const bool p1Silent = g_profile == 1 && g_vclass[i] != 0; // P1: only URLLC vehicles send commands (alerts wake others)\n'
     '                snd->Setup(InetSocketAddress(ueIf.GetAddress(i), port), packetSize, p1Silent ? Seconds(1e6) : Seconds(interval));\n'
     '                snd->SetAperiodic(g_profile == 1);\n'),
    ('                { // eMBB downlink (maps / video)\n',
     '                if (g_profile == 0 || g_vclass[i] == 1)\n                { // eMBB downlink (maps / video; P1: eMBB vehicles only)\n'),
    ('                for (int u = 0; u < 2; ++u) // uplink: mMTC sensor reports, URLLC status messages\n                {\n',
     '                if (g_profile == 1 && g_vclass[i] == 1) // P1: eMBB uplink cooperative perception\n                {\n'
     '                    UdpServerHelper ps(13000 + i);\n                    ApplicationContainer b1 = ps.Install(remoteHost);\n'
     '                    b1.Start(Seconds(0.5));\n                    b1.Stop(Seconds(simEnd));\n'
     '                    UdpClientHelper pc(inetIf.GetAddress(1), 13000 + i);\n'
     '                    pc.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));\n'
     '                    pc.SetAttribute("Interval", TimeValue(Seconds(1.0 / percRate)));\n'
     '                    pc.SetAttribute("PacketSize", UintegerValue(percPkt));\n'
     '                    ApplicationContainer b2 = pc.Install(ueNodes.Get(i));\n'
     '                    b2.Start(Seconds(caStart + 0.0012));\n                    b2.Stop(Seconds(t1));\n                }\n'
     '                for (int u = 0; u < 2; ++u) // uplink: mMTC sensor reports, URLLC status messages\n                {\n'
     '                    if (g_profile == 1 && g_vclass[i] != (u == 0 ? 2 : 0))\n                    {\n'
     '                        continue; // P1: mMTC reports from mMTC vehicles, status messages from URLLC vehicles\n                    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_p1'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
