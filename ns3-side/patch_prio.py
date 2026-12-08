#!/usr/bin/env python3
"""Emergency priority bearer for indore-nr-12cell.cc (apply AFTER patch_ctrl_loop.py and patch_ctrl_live.py).
usage:  python3 patch_prio.py scratch/indore-nr-12cell.cc      (writes .bak_prio first)   then ./ns3 build

New option --prioSched=1 (default 0 = exactly the old behaviour, old results stay valid):
  * gNB MAC scheduler = NrMacSchedulerTdmaQos (same TDMA family as the default NrMacSchedulerTdmaRR, but it serves
    logical channels in 5QI priority order)
  * every vehicle gets one extra dedicated QoS flow, 5QI 86 (DGBR_V2X, delay-critical GBR V2X, priority level far above the
    default flow), GBR 1 Mbit/s, MBR 2 Mbit/s, matched by a downlink packet filter on IP ToS 0xb8 (DSCP EF)
  * the downlink UDP senders become OodaSender: same packets as UdpClient (same size, SeqTs header, same timing), but their
    rate and their IP ToS can change while running
  * every 100 ms (the existing alert-rate update) a vehicle's packets are marked EF - i.e. carried on the priority flow - when
        it is the emergency vehicle or inside its alert zone (the traffic the scenario sends at alert rate), AND
        its serving cell is listed in the controller's prio_KKKK.csv (cells whose current OODA plan is Emergency)
    otherwise they use the default flow, as before
  * req_KKKK_ue.csv gets a column prio_pkts (packets of that vehicle sent on the priority flow in the window)
Without prio files (old controllers) no vehicle is ever prioritised, but the scheduler is still the QoS one: compare runs with
--prioSched=1 only against baselines that also ran with --prioSched=1."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'OodaSender' in s: sys.exit('already patched')
if 'ctrlDir' not in s or 'mean_jitter_ms,tx_bytes,rx_bytes,speed_mps' not in s: sys.exit('apply patch_ctrl_loop.py and patch_ctrl_live.py first')

SENDER = r'''/* ---------------------------------------------------------------- emergency priority bearer (patch_prio.py) */
static bool g_prioOn = false;          // --prioSched=1
static std::set<uint32_t> g_prioCells; // sites whose current OODA plan is Emergency (prio_KKKK.csv)
static uint32_t ServingSite(uint32_t i); // defined below

/* downlink UDP sender: the same packets as UdpClient (PacketSize bytes incl. 12-byte SeqTs header), but rate and IP ToS
   can be changed while it runs; ToS 0xb8 (EF) packets are mapped by the packet filter onto the 5QI-86 priority flow */
class OodaSender : public Application
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::OodaSender").SetParent<Application>().AddConstructor<OodaSender>();
        return tid;
    }
    void Setup(Address peer, uint32_t size, Time interval)
    {
        m_peer = peer;
        m_size = size;
        m_interval = interval;
    }
    void SetInterval(Time t)
    {
        m_interval = t;
    }
    void SetPrio(bool on)
    {
        if (on != m_prio && m_socket)
        {
            m_socket->SetIpTos(on ? 0xb8 : 0x00);
        }
        m_prio = on;
    }
    uint64_t m_prioPkts = 0;

  private:
    void StartApplication() override
    {
        m_socket = Socket::CreateSocket(GetNode(), UdpSocketFactory::GetTypeId());
        m_socket->Bind();
        m_socket->Connect(m_peer);
        m_socket->SetIpTos(m_prio ? 0xb8 : 0x00);
        m_ev = Simulator::Schedule(Seconds(0.0), &OodaSender::Send, this);
    }
    void StopApplication() override
    {
        Simulator::Cancel(m_ev);
        if (m_socket)
        {
            m_socket->Close();
        }
    }
    void Send()
    {
        SeqTsHeader h;
        h.SetSeq(m_seq++);
        Ptr<Packet> pk = Create<Packet>(m_size > 12 ? m_size - 12 : 0);
        pk->AddHeader(h);
        if (m_socket->Send(pk) >= 0 && m_prio)
        {
            m_prioPkts++;
        }
        m_ev = Simulator::Schedule(m_interval, &OodaSender::Send, this);
    }
    Ptr<Socket> m_socket;
    Address m_peer;
    uint32_t m_size = 512;
    Time m_interval = Seconds(0.01);
    EventId m_ev;
    uint32_t m_seq = 0;
    bool m_prio = false;
};
static std::vector<Ptr<OodaSender>> g_snd; // per vehicle (prioSched only)
static std::vector<uint64_t> g_prioPrev;

static uint64_t
PrioDelta(uint32_t i)
{
    if (i >= g_snd.size() || !g_snd[i])
    {
        return 0;
    }
    if (g_prioPrev.size() < g_snd.size())
    {
        g_prioPrev.resize(g_snd.size(), 0);
    }
    const uint64_t c = g_snd[i]->m_prioPkts;
    const uint64_t d = c - g_prioPrev[i];
    g_prioPrev[i] = c;
    return d;
}

'''

reps = [
    ('#include <map>\n', '#include <map>\n#include <set>\n'),
    ('/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n',
     SENDER + '/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n'),
    ('struct CliRef\n{\n    Ptr<UdpClient> app;\n    const Traj* tr;\n    bool isAmb;\n};',
     'struct CliRef\n{\n    Ptr<UdpClient> app;\n    const Traj* tr;\n    bool isAmb;\n    Ptr<OodaSender> snd; // prioSched only\n    uint32_t ue = 0;\n};'),
    ('''        double rate = g_baseRate;
        if (ambOn)
        {
            if (c.isAmb)
            {
                rate = g_ambRate;
            }
            else if (now >= c.tr->front().t && now < c.tr->back().t)
            {
                const Vector pp = PosAt(*c.tr, now);
                if (std::hypot(pp.x - ap.x, pp.y - ap.y) <= g_alertR)
                {
                    rate = g_alertRate;
                }
            }
        }
        c.app->SetAttribute("Interval", TimeValue(Seconds(1.0 / rate)));''',
     '''        double rate = g_baseRate;
        bool urgent = false; // emergency vehicle, or a vehicle inside its alert zone (alert-rate traffic)
        if (ambOn)
        {
            if (c.isAmb)
            {
                rate = g_ambRate;
                urgent = true;
            }
            else if (now >= c.tr->front().t && now < c.tr->back().t)
            {
                const Vector pp = PosAt(*c.tr, now);
                if (std::hypot(pp.x - ap.x, pp.y - ap.y) <= g_alertR)
                {
                    rate = g_alertRate;
                    urgent = true;
                }
            }
        }
        if (c.snd)
        {
            c.snd->SetInterval(Seconds(1.0 / rate));
            c.snd->SetPrio(g_prioOn && urgent && g_prioCells.count(ServingSite(c.ue)) > 0);
        }
        else
        {
            c.app->SetAttribute("Interval", TimeValue(Seconds(1.0 / rate)));
        }'''),
    ('''            return n;
        }
        if (std::chrono''',
     '''            if (g_prioOn)
            {
                char pb[64];
                std::snprintf(pb, sizeof(pb), "prio_%04u.csv", k);
                std::ifstream pin(CtrlPath(pb)); // written by the controller before resp_k; missing = no priority
                g_prioCells.clear();
                std::string pl;
                std::getline(pin, pl); // header
                while (std::getline(pin, pl))
                {
                    if (!pl.empty() && pl.back() == '\\r')
                    {
                        pl.pop_back();
                    }
                    if (!pl.empty())
                    {
                        g_prioCells.insert((uint32_t)std::stoul(pl));
                    }
                }
            }
            return n;
        }
        if (std::chrono'''),
    ('" changed " << nch << " site(s)" << std::endl;',
     '" changed " << nch << " site(s)" << (g_prioOn ? ", priority cells " + std::to_string(g_prioCells.size()) : std::string()) << std::endl;'),
    ('<< ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << "\\n";',
     '<< ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << "," << PrioDelta(i) << "\\n";'),
    (',mean_jitter_ms,tx_bytes,rx_bytes,speed_mps\\n"', ',mean_jitter_ms,tx_bytes,rx_bytes,speed_mps,prio_pkts\\n"'),
    ('    double hysteresisDb = 3.0, tttMs = 256.0, mobilityMs = 100.0;\n',
     '    double hysteresisDb = 3.0, tttMs = 256.0, mobilityMs = 100.0;\n    bool prioSched = false;\n'),
    ('    cmd.AddValue("mobilityMs", "UE position update period ms", mobilityMs);\n',
     '    cmd.AddValue("mobilityMs", "UE position update period ms", mobilityMs);\n'
     '    cmd.AddValue("prioSched", "1 = QoS scheduler + 5QI-86 priority flow for emergency traffic in cells listed in prio_KKKK.csv", prioSched);\n'),
    ('    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());\n',
     '    if (prioSched)\n    {\n        nrHelper->SetSchedulerTypeId(NrMacSchedulerTdmaQos::GetTypeId()); // [NR-API]\n        g_prioOn = true;\n    }\n'
     '    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());\n'),
    ('    nrHelper->AttachToClosestGnb(ueDevs, gnbDevs);\n',
     '''    nrHelper->AttachToClosestGnb(ueDevs, gnbDevs);
    if (prioSched)
    {
        for (uint32_t i = 0; i < nUe; ++i)
        {
            Ptr<NrQosRule> rule = Create<NrQosRule>();
            NrQosRule::PacketFilter pf;
            pf.direction = NrQosRule::DOWNLINK;
            pf.typeOfService = 0xb8;
            pf.typeOfServiceMask = 0xff;
            rule->Add(pf);
            NrGbrQosInformation q;
            q.gbrDl = 1000000;
            q.mbrDl = 2000000;
            NrQosFlow flow(NrQosFlow::DGBR_V2X, q);
            nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), flow, rule); // [NR-API]
        }
        std::cout << "priority flow ON: TdmaQos scheduler; ToS 0xb8 -> 5QI 86 (DGBR_V2X) dedicated flow per vehicle\\n";
    }
'''),
    ('    const double interval = 1.0 / packetRate;\n',
     '    const double interval = 1.0 / packetRate;\n    g_snd.assign(nUe, Ptr<OodaSender>());\n'),
    ('''            ApplicationContainer ca = client.Install(remoteHost);
            ca.Start(Seconds(caStart));
            ca.Stop(Seconds(tr.back().t));
            if (!ambId.empty())
            {
                g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, ids[i] == ambId});
            }''',
     '''            if (prioSched)
            {
                Ptr<OodaSender> snd = CreateObject<OodaSender>();
                snd->Setup(InetSocketAddress(ueIf.GetAddress(i), port), packetSize, Seconds(interval));
                remoteHost->AddApplication(snd);
                snd->SetStartTime(Seconds(caStart));
                snd->SetStopTime(Seconds(tr.back().t));
                g_snd[i] = snd;
                if (!ambId.empty())
                {
                    CliRef c{};
                    c.tr = &tr;
                    c.isAmb = ids[i] == ambId;
                    c.snd = snd;
                    c.ue = i;
                    g_clis.push_back(c);
                }
            }
            else
            {
                ApplicationContainer ca = client.Install(remoteHost);
                ca.Start(Seconds(caStart));
                ca.Stop(Seconds(tr.back().t));
                if (!ambId.empty())
                {
                    g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, ids[i] == ambId});
                }
            }'''),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once:\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_prio'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
