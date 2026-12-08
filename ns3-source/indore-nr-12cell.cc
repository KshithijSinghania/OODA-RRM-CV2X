/*
 * indore-nr-12cell.cc   --   C-V2X / 5G-LENA / SUMO, 12 cells, handover, logging
 *
 * Built on indore-nr-sumo-s1-corrected.cc (same channel / band / FlowMonitor
 * window logic), changed as follows:
 *   - 12 gNBs at the pipeline's CELL_SITES (site 0 = macro, 1..11 = RSU/small)
 *   - mobility read from traj.csv made from SUMO fcd.xml (fcd_to_traj.py)
 *   - X2 + NrA3RsrpHandoverAlgorithm so vehicles really change serving cell
 *   - per (vehicle x 5 s window) row now also has serving_cell, handovers,
 *     rsrp_dbm, sinr_db, x, y
 *   - second CSV: one row per (cell x window) with attached UEs and traffic
 *
 * NOT COMPILED BY THE AUTHOR.  Every line that depends on a 5G-LENA API
 * I could not check is tagged  [NR-API].  If one fails to compile, fix that
 * line (or set OODA_ENABLE_HANDOVER / OODA_ENABLE_RADIO_TRACES to 0) and send
 * me the compiler output.
 *
 * Run (from the ns-3 root):
 *   ./ns3 run "indore-nr-12cell --trajFile=traj_S3.csv --situation=S3"
 */

#include "ns3/applications-module.h"
#include "ns3/core-module.h"
#include "ns3/flow-monitor-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/nr-module.h"

#include <random> // patch_obs.py
#include "ns3/point-to-point-module.h"
#include "ns3/nr-mac-scheduler-tdma-qos.h"
#include "ns3/nr-mac-scheduler-lc-alg.h"
#include "ns3/nr-mac-scheduler-lcg.h"
#include "ns3/nr-mac-scheduler-ue-info.h"
#include "ns3/nr-pdcp-header.h"
#include "ns3/nr-rlc.h"
#include "ns3/nr-mac-scheduler-ns3.h"
#include "ns3/seq-ts-header.h"
#include "ns3/udp-header.h"
#include "ns3/ipv4-header.h"
#include "ns3/udp-server.h"
#include "ns3/udp-client.h"
#include <tuple>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <array>
#include <map>
#include <unordered_map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include <cstdio>
#include <thread>

using namespace ns3;

NS_LOG_COMPONENT_DEFINE("IndoreNr12Cell");

#define OODA_ENABLE_HANDOVER 1       // X2 + A3 handover            [NR-API]
#define OODA_ENABLE_RADIO_TRACES 1   // RSRP/SINR + HO-end traces   [NR-API]

static constexpr double WINDOW_SIZE = 5.0;

/* Same coordinates / order as config.CELL_SITES in the Python pipeline. */
static const double SITES[12][2] = {
    {1824.7, 395.1}, {1492.5, 394.0}, {1725.5, 722.1}, {2196.9, 702.4},
    {1882.2, 608.9}, {1404.6, 666.8}, {353.4, 767.4},  {1026.1, 687.0},
    {1092.5, 323.6}, {687.7, 283.3},  {234.0, 259.0},  {2006.1, 1299.7}};
static uint32_t N_SITES = 12; // --nSites (first N of SITES), for speed tests

/* ------------------------------------------------------------------ mobility */
struct Pt
{
    double t, x, y, speed, accel;
};
using Traj = std::vector<Pt>;
static std::map<std::string, Traj> g_traj; // lives for the whole run
static double g_tOffset = 0.0; // chunk start (s) added to output window times
static double g_warmup = 0.0;  // output windows ending before this are flagged warmup=1

static Vector
PosAt(const Traj& tr, double t)
{
    if (t <= tr.front().t)
    {
        return Vector(tr.front().x, tr.front().y, 1.5);
    }
    if (t >= tr.back().t)
    {
        return Vector(tr.back().x, tr.back().y, 1.5);
    }
    auto it = std::upper_bound(tr.begin(), tr.end(), t, [](double v, const Pt& p) { return v < p.t; });
    const Pt& b = *it;
    const Pt& a = *(it - 1);
    const double f = (t - a.t) / (b.t - a.t);
    return Vector(a.x + f * (b.x - a.x), a.y + f * (b.y - a.y), 1.5);
}

/* velocity of the SUMO segment containing t (m/s, x/y); zero outside the trace */
static Vector
VelAt(const Traj& tr, double t)
{
    if (t < tr.front().t || t >= tr.back().t)
    {
        return Vector(0, 0, 0);
    }
    auto it = std::upper_bound(tr.begin(), tr.end(), t, [](double v, const Pt& p) { return v < p.t; });
    const Pt& b = *it;
    const Pt& a = *(it - 1);
    const double dt = b.t - a.t;
    return Vector((b.x - a.x) / dt, (b.y - a.y) / dt, 0.0);
}

/* linearly interpolated SUMO speed (m/s) or acceleration (m/s^2) at t */
static double
ScalarAt(const Traj& tr, double t, bool accel)
{
    auto get = [accel](const Pt& p) { return accel ? p.accel : p.speed; };
    if (t <= tr.front().t)
    {
        return get(tr.front());
    }
    if (t >= tr.back().t)
    {
        return get(tr.back());
    }
    auto it = std::upper_bound(tr.begin(), tr.end(), t, [](double v, const Pt& p) { return v < p.t; });
    const Pt& b = *it;
    const Pt& a = *(it - 1);
    return get(a) + (t - a.t) / (b.t - a.t) * (get(b) - get(a));
}

static void
MoveUe(Ptr<ConstantVelocityMobilityModel> m, const Traj* tr, Time period)
{
    const double now = Simulator::Now().GetSeconds();
    m->SetPosition(PosAt(*tr, now));
    m->SetVelocity(VelAt(*tr, now)); // gives the 3GPP channel a real Doppler
    if (Simulator::Now().GetSeconds() < tr->back().t)
    {
        Simulator::Schedule(period, &MoveUe, m, tr, period);
    }
}

static bool
LoadTraj(const std::string& file, uint32_t maxVehicles, double tStart, double tEnd)
{
    std::ifstream in(file);
    if (!in.is_open())
    {
        std::cerr << "ERROR: cannot open " << file << std::endl;
        return false;
    }
    std::string line;
    std::getline(in, line); // header: vehicle_id,time,x,y
    while (std::getline(in, line))
    {
        std::stringstream ss(line);
        std::string id, t, x, y, sp, an, ac;
        std::getline(ss, id, ',');
        std::getline(ss, t, ',');
        std::getline(ss, x, ',');
        std::getline(ss, y, ',');
        std::getline(ss, sp, ',');
        std::getline(ss, an, ',');
        std::getline(ss, ac, ',');
        if (id.empty() || y.empty())
        {
            continue;
        }
        if (maxVehicles && !g_traj.count(id) && g_traj.size() >= maxVehicles)
        {
            continue;
        }
        const double tt = std::stod(t);
        if (tt < tStart || (tEnd > 0.0 && tt > tEnd))
        {
            continue; // outside this chunk
        }
        g_traj[id].push_back({tt - tStart, std::stod(x), std::stod(y),
                              sp.empty() ? 0.0 : std::stod(sp), ac.empty() ? 0.0 : std::stod(ac)});
    }
    for (auto& kv : g_traj)
    {
        std::sort(kv.second.begin(), kv.second.end(), [](const Pt& a, const Pt& b) { return a.t < b.t; });
    }
    return !g_traj.empty();
}

/* ---------------------------------------------------------------- link adaptation (patch_la.py) */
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

/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, --diag=1) */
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

/* ---------------------------------------------------------------- emergency priority bearer (patch_prio.py) */
static bool g_prioOn = false;          // --prioSched=1
static std::set<uint32_t> g_prioCells; // sites whose current OODA plan is Emergency (prio_KKKK.csv)
static uint32_t ServingSite(uint32_t i); // defined below

/* downlink UDP sender: the same packets as UdpClient (PacketSize bytes incl. 12-byte SeqTs header), but rate and IP ToS
   can be changed while it runs; ToS 0xb8 (EF) packets are mapped by the packet filter onto the 5QI-75 priority flow */
/* ---------------------------------------------------------------- scenario profile P1 (patch_p1.py) */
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
        if (g_profile == 1 && m_ev.IsPending() && Simulator::GetDelayLeft(m_ev) > t) // P1: a silent sender wakes up at once
        {
            Simulator::Cancel(m_ev);
            m_ev = Simulator::Schedule(t, &OodaSender::Send, this);
        }
    }
    void SetAperiodic(bool on)
    {
        m_aper = on;
        if (on && !m_exp)
        {
            m_exp = CreateObject<ExponentialRandomVariable>();
        }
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
    bool IsPrio() const
    {
        return m_prio;
    }
    uint32_t m_dgUe = std::numeric_limits<uint32_t>::max(); // vehicle index (patch_diag.py)

  private:
    void StartApplication() override
    {
        m_socket = Socket::CreateSocket(GetNode(), UdpSocketFactory::GetTypeId());
        m_socket->Bind();
        m_socket->Connect(m_peer);
        m_socket->SetIpTos(m_prio ? 0xb8 : 0x00);
        m_ev = Simulator::Schedule(m_interval >= Seconds(1e5) ? m_interval : Seconds(0.0), &OodaSender::Send, this);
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
        if (g_diag && m_dgUe != std::numeric_limits<uint32_t>::max())
        {
            DiagSend(m_dgUe, 0, m_seq, m_prio);
        }
        h.SetSeq(m_seq++);
        Ptr<Packet> pk = Create<Packet>(m_size > 12 ? m_size - 12 : 0);
        pk->AddHeader(h);
        if (m_socket->Send(pk) >= 0 && m_prio)
        {
            m_prioPkts++;
        }
        Time gap = m_interval;
        if (m_aper && m_interval < Seconds(1e5)) // TR 37.885 aperiodic: T/2 + exponential with mean T/2
        {
            gap = m_interval / 2 + Seconds(m_exp->GetValue(m_interval.GetSeconds() / 2.0, 0.0));
        }
        m_ev = Simulator::Schedule(gap, &OodaSender::Send, this);
    }
    Ptr<Socket> m_socket;
    Address m_peer;
    uint32_t m_size = 512;
    Time m_interval = Seconds(0.01);
    EventId m_ev;
    uint32_t m_seq = 0;
    bool m_prio = false;
    bool m_aper = false;
    Ptr<ExponentialRandomVariable> m_exp;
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

/* ---------------------------------------------------------------- multi-class traffic + vehicle power (patch_mc.py) */
static bool g_mc = false;                  // --multiClass=1
static std::ofstream g_cls;                // <outPrefix>_class_5s.csv
static bool g_uePowOn = false;             // --uePowCtrl=1
static std::map<uint32_t, double> g_uePow; // site -> vehicle transmit power (dBm), from uepow_KKKK.csv
static std::vector<double> g_ueCur;
static double g_ueDefault = 23.0;

/* ---------------------------------------------------------------- per-class downlink resource split (patch_split.py) */
struct OodaPrb
{
    double urllc = 0.0, embb = 0.0, mmtc = 0.0;
    bool embbFirst = false;
};
static bool g_prbOn = false;                                              // --prbSplit=1
static std::map<uint32_t, OodaPrb> g_prb;                                 // site -> shares in force (prb_KKKK.csv)
static std::map<uint16_t, std::map<uint16_t, uint32_t>> g_prbFirstGrant; // cellId -> rnti -> bytes pass 1 gave the first class
static uint16_t g_prbCurCell = 0, g_prbCurRnti = 0;                       // the vehicle whose DCI was just created
static std::map<uint32_t, std::array<double, 2>> g_prbBytes;             // site -> downlink bytes given to {urllc, embb} (window)
static std::ofstream g_prbLog;
static const uint8_t OODA_EMBB_5QI = 8; // NGBR_VIDEO_TCP_PREMIUM: the eMBB flow; every other data flow is URLLC
/* ---------------------------------------------------------------- busy cells serve URLLC first (patch_b2.py) */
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
/* ---------------------------------------------------------------- rule enforcer R0 (patch_qrule.py) */
static bool g_ufAll = false;  // --ufAll=1: fixed arm, URLLC first in every site
static bool g_qRule = false;  // --qRule=1: rule R0
static constexpr double QR_EMBB_Q = 4096.0, QR_HOL_MS = 50.0, QR_HOLD_S = 1.0;
struct QrTick
{
    double slots = 0, be = 0, hol = 0; // per 100 ms tick: demand slots, eMBB bytes summed over slots, max URLLC HOL (ms)
};
struct QrWin
{
    double ticks = 0, on = 0, sw = 0, be = 0, hol = 0, holMax = 0;
};
static std::map<uint32_t, QrTick> g_qrTick;
static std::map<uint32_t, QrWin> g_qrWin;
static std::set<uint32_t> g_qrOn;           // sites where R0 has URLLC first on
static std::map<uint32_t, double> g_qrLast; // site -> time of the last change
static std::ofstream g_qrLog;

static const struct OodaPrb*
SplitFor(uint32_t site)
{
    if (g_ufAll || (g_qRule && g_qrOn.count(site)))
    {
        return &B2_URLLC_FIRST; // patch_qrule.py: fixed arm or rule R0
    }
    if (g_b2UrllcFirst && g_b2Busy.count(site))
    {
        return &B2_URLLC_FIRST; // enforcer override in a busy site
    }
    const auto it = g_prb.find(site);
    return it == g_prb.end() ? nullptr : &it->second;
}


/* ---------------------------------------------------------------- per-tick fast layer (patch_fast.py) */
static int g_fastMode = 0;                                   // --fastMode: 0 off, 1 slot only, 2 calibrated model controller
static double g_fastTickMs = 100.0, g_fastHoldMs = 2000.0, g_fastMargin = 0.01, g_fastMinOff = -12.0;
static double g_fastSettleMs = 2000.0; // v2: ignore a cell's reports this long after its power changed
static int g_fastEmbbGuard = 1;        // v2: no setting with predicted eMBB loss above all-default
static double g_fmLoadA[2] = {0.0, 0.0}, g_fmLoadB[2] = {0.0, 0.0}; // v2 load term per class (0 urllc, 1 embb)
static double g_fmBwHz = 20e6;
static double g_fmAlpha = 0.357, g_fmNoiseMw = 2.9e-13, g_fmHyst = 3.0;
static std::vector<double> g_fmCent;                         // SINR bin centres (dB)
static std::map<std::string, std::vector<double>> g_fmLog;   // "urllc-dl:0" -> log(loss) per bin (":1" = with handover)
static std::vector<std::array<double, 12>> g_gain;           // per vehicle: latest path gain per site (dB)
static std::vector<std::array<double, 12>> g_gainT;          // time of that report (s)
static std::vector<double> g_ueRate;                         // per vehicle: URLLC DL packets/s now
static double g_embbPps = 0.0;                               // per vehicle: eMBB DL packets/s
static std::vector<double> g_baseTx, g_fastOff, g_fastLast;
static std::map<uint32_t, std::pair<double, double>> g_fastW; // site -> (w_urllc, w_embb) from fast_KKKK.csv
static std::ofstream g_fastLog;
static uint64_t g_fastChanges = 0;
static std::map<uint16_t, uint32_t> g_fastCellSite;          // nr cellId -> site (filled at setup)

/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */
struct CliRef
{
    Ptr<UdpClient> app;
    const Traj* tr;
    bool isAmb;
    Ptr<OodaSender> snd; // prioSched only
    uint32_t ue = 0;
};
static std::vector<CliRef> g_clis;
static const Traj* g_amb = nullptr;      // first emergency vehicle
static std::vector<const Traj*> g_ambs; // all emergency vehicles with a trajectory (patch_emerg.py)
static std::set<std::string> g_emIds;   // --emergencyIds (+ --ambulanceId)
static std::vector<double> g_camRx;     // per vehicle: status messages (URLLC uplink) received this window
static double g_alertR = 300.0, g_baseRate = 100.0, g_alertRate = 150.0, g_ambRate = 200.0, g_ambEnd = 0.0;

static void
UpdateRates(Time period)
{
    const double now = Simulator::Now().GetSeconds();
    std::vector<Vector> aps; // positions of the emergency vehicles on the road now
    for (const Traj* t : g_ambs)
    {
        if (now >= t->front().t && now < t->back().t)
        {
            aps.push_back(PosAt(*t, now));
        }
    }
    const bool ambOn = !aps.empty();
    for (const auto& c : g_clis)
    {
        double rate = (g_profile == 1 && c.ue < g_vclass.size() && g_vclass[c.ue] != 0) ? 0.0 : g_baseRate; // P1: only URLLC vehicles
        bool urgent = false; // emergency vehicle, or a vehicle inside the alert zone of any emergency vehicle
        if (ambOn && now >= c.tr->front().t && now < c.tr->back().t)
        {
            if (c.isAmb)
            {
                rate = g_ambRate;
                urgent = true;
            }
            else
            {
                const Vector pp = PosAt(*c.tr, now);
                for (const auto& ap : aps)
                {
                    if (std::hypot(pp.x - ap.x, pp.y - ap.y) <= g_alertR)
                    {
                        rate = g_alertRate;
                        urgent = true;
                        break;
                    }
                }
            }
        }
        if (c.snd)
        {
            c.snd->SetInterval(rate > 0.0 ? Seconds(1.0 / rate) : Seconds(1e6)); // 1e6 s = silent (P1)
            if (c.ue < g_ueRate.size())
            {
                g_ueRate[c.ue] = rate;
            }
            c.snd->SetPrio(g_prioOn && urgent && g_prioCells.count(ServingSite(c.ue)) > 0);
            if (c.ue < g_dgUrgent.size())
            {
                g_dgUrgent[c.ue] = urgent ? 1 : 0;
            }
        }
        else
        {
            c.app->SetAttribute("Interval", TimeValue(Seconds(1.0 / rate)));
        }
    }
    if (now < g_ambEnd)
    {
        Simulator::Schedule(period, &UpdateRates, period);
    }
}

/* ---------------------------------------------------------------- closed-loop control state */
static std::string g_ctrlDir;         // empty = no closed loop
static double g_ctrlTimeout = 7200.0; // s of wall time to wait for a controller reply
static uint32_t g_ctrlK = 0;          // window counter
static std::vector<double> g_curTx;   // current TxPower per site (dBm)

/* ---------------------------------------------------------------- per-window TX power schedule (policy actuation) */
static std::vector<Ptr<NrGnbPhy>> g_gnbPhy;
static uint32_t g_powApplied = 0;

static void
SetSiteTx(uint32_t site, double dbm)
{
    if (site < g_gnbPhy.size())
    {
        g_gnbPhy[site]->SetAttribute("TxPower", DoubleValue(dbm)); // [NR-API] runtime change, read at the next slot
        g_powApplied++;
        if (site < g_curTx.size())
        {
            g_curTx[site] = dbm;
        }
    }
}

/* returns number of scheduled changes, or -1 if the file cannot be opened */
static int
LoadPowerSchedule(const std::string& file, double tStart)
{
    std::ifstream in(file);
    if (!in.is_open())
    {
        std::cerr << "ERROR: cannot open power schedule " << file << std::endl;
        return -1;
    }
    std::string line;
    std::getline(in, line); // header
    int n = 0;
    while (std::getline(in, line))
    {
        std::stringstream ss(line);
        std::string t, site, dbm;
        std::getline(ss, t, ',');
        std::getline(ss, site, ',');
        std::getline(ss, dbm, ',');
        if (t.empty() || site.empty() || dbm.empty())
        {
            continue;
        }
        const double when = std::max(0.0, std::stod(t) - tStart);
        Simulator::Schedule(Seconds(when), &SetSiteTx, (uint32_t)std::stoul(site), std::stod(dbm));
        n++;
    }
    return n;
}

/* ---------------------------------------------------------------- closed-loop handshake */
static std::string
CtrlPath(const std::string& name)
{
    return g_ctrlDir + "/" + name;
}

/* waits for resp_<k>.csv (header, then 'site,tx_dbm' lines) and applies it; returns #sites changed, -1 on timeout */
static int
CtrlWaitApply(uint32_t k)
{
    char buf[64];
    std::snprintf(buf, sizeof(buf), "resp_%04u.csv", k);
    const std::string f = CtrlPath(buf);
    const auto t0 = std::chrono::steady_clock::now();
    while (true)
    {
        std::ifstream in(f);
        if (in.is_open())
        {
            std::string line;
            std::getline(in, line); // header
            int n = 0;
            while (std::getline(in, line))
            {
                std::stringstream ss(line);
                std::string site, dbm;
                std::getline(ss, site, ',');
                std::getline(ss, dbm, ',');
                if (site.empty() || dbm.empty())
                {
                    continue;
                }
                const uint32_t st = (uint32_t)std::stoul(site);
                const double v = std::stod(dbm);
                if (g_fastMode == 0 && st < g_curTx.size() && std::fabs(v - g_curTx[st]) > 1e-9) // fast layer owns power
                {
                    SetSiteTx(st, v);
                    n++;
                }
            }
            if (g_fastMode > 0)
            {
                char fb[64];
                std::snprintf(fb, sizeof(fb), "fast_%04u.csv", k);
                std::ifstream fin(CtrlPath(fb)); // per-cell class weights for the fast layer; missing = keep
                if (fin)
                {
                    g_fastW.clear();
                    std::string fl;
                    std::getline(fin, fl); // header
                    while (std::getline(fin, fl))
                    {
                        if (!fl.empty() && fl.back() == '\r')
                        {
                            fl.pop_back();
                        }
                        std::stringstream fs(fl);
                        std::string a, b, c;
                        if (std::getline(fs, a, ',') && std::getline(fs, b, ',') && std::getline(fs, c, ','))
                        {
                            g_fastW[(uint32_t)std::stoul(a)] = {std::stod(b), std::stod(c)};
                        }
                    }
                }
            }
            if (g_prbOn)
            {
                char rb[64];
                std::snprintf(rb, sizeof(rb), "prb_%04u.csv", k);
                std::ifstream rin(CtrlPath(rb)); // written by the controller before resp_k; missing = keep
                if (rin)
                {
                    g_prb.clear(); // the file lists every site that has a split now
                }
                std::string rl;
                std::getline(rin, rl); // header
                while (std::getline(rin, rl))
                {
                    if (!rl.empty() && rl.back() == '\r')
                    {
                        rl.pop_back();
                    }
                    std::stringstream ss(rl);
                    std::string f[5];
                    for (int j = 0; j < 5 && std::getline(ss, f[j], ','); ++j)
                    {
                    }
                    if (!f[0].empty() && !f[2].empty())
                    {
                        OodaPrb x;
                        x.urllc = std::stod(f[1]);
                        x.embb = std::stod(f[2]);
                        x.mmtc = f[3].empty() ? 0.0 : std::stod(f[3]);
                        x.embbFirst = f[4] == "embb";
                        g_prb[(uint32_t)std::stoul(f[0])] = x;
                    }
                }
            }
            if (g_uePowOn)
            {
                char ub[64];
                std::snprintf(ub, sizeof(ub), "uepow_%04u.csv", k);
                std::ifstream uin(CtrlPath(ub)); // written by the controller before resp_k; missing = keep
                std::string ul;
                std::getline(uin, ul); // header
                while (std::getline(uin, ul))
                {
                    if (!ul.empty() && ul.back() == '\r')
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
                char pb[64];
                std::snprintf(pb, sizeof(pb), "prio_%04u.csv", k);
                std::ifstream pin(CtrlPath(pb)); // written by the controller before resp_k; missing = no priority
                g_prioCells.clear();
                std::string pl;
                std::getline(pin, pl); // header
                while (std::getline(pin, pl))
                {
                    if (!pl.empty() && pl.back() == '\r')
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
        if (std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count() > g_ctrlTimeout)
        {
            std::cerr << "WARNING: no controller reply " << f << " within " << g_ctrlTimeout << " s; keeping power\n";
            return -1;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
}

/* ------------------------------------------------------------- radio logging */
static bool g_nbrOn = false;                                              // --nbrLog=1 (patch_nbr.py)
static std::vector<std::map<uint16_t, std::pair<double, uint32_t>>> g_nbr; // per vehicle: cellId -> (sum mW, reports)
static std::ofstream g_nbrLog;
struct UeWin
{
    double rsrpSum = 0.0; // linear mW
    uint32_t rn = 0;
    double sinrSum = 0.0; // linear
    uint32_t n = 0;
    uint32_t ho = 0;
};
static std::vector<UeWin> g_ueWin;

static void
OnSinr(uint32_t idx, uint16_t cellId, uint16_t rnti, double sinr, uint16_t bwpId)
{
    // DlCtrlSinr: (cellId, rnti, sinr [linear], bwpId)
    if (sinr > 0.0 && std::isfinite(sinr))
    {
        UeWin& w = g_ueWin[idx];
        w.sinrSum += sinr;
        w.n++;
        if (idx < g_dgSinr.size())
        {
            g_dgSinr[idx] = sinr;
        }
    }
}

static void
OnUeMeas(uint32_t idx, uint16_t rnti, uint16_t cellId, double rsrp, double rsrq, bool isServing, uint8_t ccId)
{
    if (g_fastMode > 0 && std::isfinite(rsrp) && idx < g_gain.size())
    {
        const auto st = g_fastCellSite.find(cellId);
        if (st != g_fastCellSite.end() && st->second < 12 && st->second < g_curTx.size() &&
            (st->second >= g_fastLast.size() || Simulator::Now().GetSeconds() - g_fastLast[st->second] >= g_fastSettleMs / 1000.0))
        {
            g_gain[idx][st->second] = rsrp - g_curTx[st->second]; // path gain = RSRP - that cell's power now
            g_gainT[idx][st->second] = Simulator::Now().GetSeconds();
        }
    }
    if (std::isfinite(rsrp) && idx < g_laRsrp.size())
    {
        g_laRsrp[idx][cellId] = {rsrp, Simulator::Now().GetSeconds()}; // latest report per cell (patch_la.py)
    }
    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())
    {
        auto& e = g_nbr[idx][cellId]; // every measured cell, serving or not
        e.first += std::pow(10.0, rsrp / 10.0);
        e.second++;
    }
    // ReportUeMeasurements: RSRP in dBm, serving cell only
    if (isServing && std::isfinite(rsrp))
    {
        UeWin& w = g_ueWin[idx];
        w.rsrpSum += std::pow(10.0, rsrp / 10.0);
        w.rn++;
    }
}

static void
OnHandoverEnd(uint32_t idx, uint64_t imsi, uint16_t cellId, uint16_t rnti)
{
    g_ueWin[idx].ho++;
}

/* -------------------------------------------------------------- window dump */
struct Prev
{
    uint32_t txP = 0, rxP = 0;
    uint64_t txB = 0, rxB = 0;
    double delay = 0.0, jitter = 0.0;
};

struct Ctx
{
    Ptr<FlowMonitor> monitor;
    Ptr<Ipv4FlowClassifier> classifier;
    Ipv4Address remoteHost;
    std::vector<std::string> ids;
    std::vector<Ipv4Address> ueIp;
    NetDeviceContainer ueDevs;
    std::map<uint16_t, uint32_t> cellToSite; // nr cellId -> site index
    std::map<FlowId, Prev> prev;
    std::ofstream ue, cell;
};
static Ctx g_ctx;

static uint32_t
ServingSite(uint32_t i)
{
    Ptr<NrUeNetDevice> d = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i));
    const uint16_t cid = d->GetRrc()->GetCellId(); // [NR-API]
    auto it = g_ctx.cellToSite.find(cid);
    return it == g_ctx.cellToSite.end() ? 999 : it->second;
}

/* ---------------------------------------------------------------- Observe fix + offset exploration (patch_obs.py) */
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
static std::string g_expSitesStr;      // --expSites (patch_explore2.py)
static std::set<uint32_t> g_expSites;
static int g_expHoldMin = 2, g_expHoldMax = 6; // --expHoldMin/--expHoldMax, windows

/* ---------------------------------------------------------------- cell individual offsets (patch_cio.py) */
static bool g_cioCtrl = false;          // --cioCtrl=1: offsets from the loop (cio_KKKK.csv)
static std::string g_cioFixed;          // --cioFixed=S:DB,...: check arm, fixed offsets
static std::map<uint32_t, double> g_cio; // site -> offset dB in force
struct CioAcc
{
    double ticks = 0, be = 0, holMax = 0, veh = 0, slots = 0; // slots: DL slots with new data (patch_busy.py)
};
static std::map<uint32_t, CioAcc> g_cioAcc; // site -> load over the current 5 s window (from the 100 ms tick)
static double g_dlSlotsPerMs = 0.0;         // downlink-capable slots per ms (patch_busy.py)
static std::ofstream g_cioLog;

static void
CioApply()
{
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i)
    {
        Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetRrc();
        for (const auto& [cell, site] : g_ctx.cellToSite)
        {
            const auto it = g_cio.find(site);
            rrc->SetCellIndividualOffset(cell, it == g_cio.end() ? 0.0 : it->second); // [NR-API] 0 = removed
        }
    }
}

/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */
static uint32_t
SiteOfCell(uint16_t cell)
{
    const auto it = g_ctx.cellToSite.find(cell);
    return it == g_ctx.cellToSite.end() ? 999 : it->second;
}

/* ---------------------------------------------------------------- link adaptation (patch_la.py) */
static void
LaTick()
{
    const double now = Simulator::Now().GetSeconds();
    g_laKey.clear();
    g_b2Veh.clear();
    for (uint32_t i = 0; i < g_ctx.ueDevs.GetN(); ++i)
    {
        Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(g_ctx.ueDevs.Get(i))->GetRrc();
        const uint16_t cid = rrc->GetCellId();
        g_laKey[(static_cast<uint32_t>(cid) << 16) | rrc->GetRnti()] = i;
        if (rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY)
        {
            g_b2Veh[SiteOfCell(cid)]++;
        }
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
    g_b2Busy.clear();
    for (uint32_t st = 0; st < 12; ++st)
    {
        const uint32_t n = g_b2Veh.count(st) ? g_b2Veh[st] : 0;
        if (n >= LA_BUSY_N)
        {
            g_b2Busy.insert(st);
        }
        B2Acc& a = g_b2Acc[st];
        a.veh += n;
        a.busy += n >= LA_BUSY_N ? 1 : 0;
        a.ovr += (g_b2UrllcFirst && n >= LA_BUSY_N) ? 1 : 0;
        a.ticks += 1;
    }
    {
        const double qrNow = Simulator::Now().GetSeconds(); // patch_qrule.py: rule R0 + logging
        for (uint32_t st = 0; st < 12; ++st)
        {
            QrTick& q = g_qrTick[st];
            const double be = q.slots > 0 ? q.be / q.slots : 0.0;
            if (g_qRule)
            {
                const bool want = be > QR_EMBB_Q || q.hol > QR_HOL_MS;
                const bool on = g_qrOn.count(st) > 0;
                const auto last = g_qrLast.find(st);
                if (want != on && (last == g_qrLast.end() || qrNow - last->second >= QR_HOLD_S - 1e-9))
                {
                    if (want)
                    {
                        g_qrOn.insert(st);
                    }
                    else
                    {
                        g_qrOn.erase(st);
                    }
                    g_qrLast[st] = qrNow;
                    g_qrWin[st].sw += 1;
                }
            }
            QrWin& w = g_qrWin[st];
            w.ticks += 1;
            w.on += (g_ufAll || g_qrOn.count(st)) ? 1 : 0;
            w.be += be;
            {
                CioAcc& ca = g_cioAcc[st]; // patch_cio.py
                ca.ticks += 1;
                ca.be += be;
                ca.holMax = std::max(ca.holMax, q.hol);
                ca.veh += g_b2Veh.count(st) ? g_b2Veh[st] : 0; // connected vehicles, every class
            }
            w.hol += q.hol;
            w.holMax = std::max(w.holMax, q.hol);
            q = QrTick();
        }
    }
    Simulator::Schedule(MilliSeconds(100), &LaTick);
}

static double
LaTarget(uint16_t cellId, uint16_t rnti)
{
    const auto it = g_laKey.find((static_cast<uint32_t>(cellId) << 16) | rnti);
    if (g_b2BusyT > 0.0 && !g_laCtrl)
    {
        return g_b2Busy.count(SiteOfCell(cellId)) ? g_b2BusyT : LA_T_DEFAULT; // patch_b2.py rank 3
    }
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
    for (auto& [st, w] : g_qrWin) // patch_qrule.py
    {
        if (w.ticks > 0 && g_qrLog.is_open())
        {
            g_qrLog << st << "," << ws + g_tOffset << "," << we + g_tOffset << "," << w.on / w.ticks << "," << w.sw << ","
                    << w.be / w.ticks << "," << w.hol / w.ticks << "," << w.holMax << "\n";
        }
        w = QrWin();
    }
    for (auto& [st, a] : g_b2Acc)
    {
        if (a.ticks > 0)
        {
            g_b2Log << st << "," << ws + g_tOffset << "," << we + g_tOffset << "," << a.veh / a.ticks << "," << a.busy / a.ticks << ","
                    << a.slots / (WINDOW_SIZE * 1000.0) << "," << (a.symAvail > 0 ? a.symUsed / a.symAvail : 0.0) << ","
                    << (a.slots > 0 ? a.bu / a.slots : 0.0) << "," << (a.slots > 0 ? a.be / a.slots : 0.0) << "," << a.ovr / a.ticks << "\n";
        }
        a = B2Acc();
    }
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

/* ---------------------------------------------------------------- loss diagnostics (patch_diag.py, fix_diag.py) */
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
DiagRx(uint32_t ue, int cls, Ptr<const Packet> p, const Address&) // fix_diag: ns-3.48 Rx carries the address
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

/* ---------------------------------------------------------------- uplink diagnostics (patch_uldiag.py) */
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


class OodaSplitLc : public NrMacSchedulerLcAlgorithm
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::OodaSplitLc").SetParent<NrMacSchedulerLcAlgorithm>().AddConstructor<OodaSplitLc>();
        return tid;
    }

  private:
    using LcMap = std::map<std::pair<Lcg, LcId>, std::pair<UnassignedBytes, AssignedBytes>>;

    static LcMap DataLcs(const std::unordered_map<uint8_t, LCGPtr>& ueLCG, bool isDl)
    {
        LcMap m = RetrieveActiveLcs(ueLCG, isDl);
        for (auto it = m.begin(); it != m.end();) // SRB0/SRB1 are served before (AssignControlBytes), as in NrMacSchedulerLcRR
        {
            it = (it->first.second == 0 || it->first.second == 1) ? m.erase(it) : std::next(it);
        }
        return m;
    }

    // round robin over the LCs of m with at most 'avail' bytes; same rules as NrMacSchedulerLcRR; returns the bytes used
    static uint32_t Fill(LcMap& m, uint32_t avail)
    {
        constexpr uint32_t kMin = 3 + 7;
        uint32_t tbs = avail;
        while (tbs >= kMin)
        {
            const auto numActive = std::count_if(m.begin(), m.end(), [](const auto& x) { return x.second.first > 0; });
            const auto numServable = std::min<std::size_t>(static_cast<std::size_t>(numActive), tbs / kMin);
            if (numServable == 0)
            {
                break;
            }
            uint32_t block = tbs / static_cast<uint32_t>(numServable);
            for (const auto& x : m)
            {
                if (x.second.first > 0)
                {
                    block = std::min(block, x.second.first);
                }
            }
            block = std::max(block, kMin);
            for (auto& x : m)
            {
                if (x.second.first == 0)
                {
                    continue;
                }
                if (tbs < kMin)
                {
                    break;
                }
                const uint32_t a = std::min(block, tbs);
                x.second.second += a;
                tbs -= a;
                x.second.first = x.second.first >= a ? x.second.first - a : 0u;
                if (tbs == 0)
                {
                    break;
                }
            }
        }
        return avail - tbs;
    }

    static void Emit(const LcMap& m, std::vector<Assignation>& ret)
    {
        for (const auto& x : m)
        {
            if (x.second.second > 0)
            {
                ret.emplace_back(x.first.first, x.first.second, x.second.second);
            }
        }
    }

    std::vector<Assignation> DoAssignBytesToDlLC(const std::unordered_map<uint8_t, LCGPtr>& ueLCG,
                                                 uint32_t tbs,
                                                 Time slotPeriod) const override
    {
        std::vector<Assignation> ret;
        LcMap all = DataLcs(ueLCG, true);
        if (all.empty())
        {
            return ret;
        }
        const uint32_t site = SiteOfCell(g_prbCurCell);
        bool split = false, embbFirst = false;
        uint32_t g1 = 0;
        const auto gc = g_prbFirstGrant.find(g_prbCurCell);
        if (gc != g_prbFirstGrant.end())
        {
            const auto r = gc->second.find(g_prbCurRnti);
            const OodaPrb* sh = SplitFor(site); // patch_b2.py: enforcer override or the plan
            if (r != gc->second.end() && sh)
            {
                split = true;
                g1 = r->second;
                embbFirst = sh->embbFirst;
            }
        }
        LcMap first, second;
        for (const auto& x : all)
        {
            const bool embb = ueLCG.at(x.first.first)->GetLC(x.first.second)->m_fiveQi == OODA_EMBB_5QI;
            (embb == embbFirst ? first : second).insert(x);
        }
        if (split)
        {
            tbs -= Fill(first, std::min(tbs, g1)); // 1. first class: what pass 1 granted it
            tbs -= Fill(second, tbs);              // 2. the other class
            tbs -= Fill(first, tbs);               // 3. leftover
            Emit(first, ret);
            Emit(second, ret);
        }
        else
        {
            Fill(all, tbs); // no split in this cell: plain round robin (= NrMacSchedulerLcRR)
            Emit(all, ret);
            first.clear();
            second.clear();
            for (const auto& x : all)
            {
                const bool embb = ueLCG.at(x.first.first)->GetLC(x.first.second)->m_fiveQi == OODA_EMBB_5QI;
                (embb ? second : first).insert(x); // for the byte log only: first = urllc, second = embb
            }
            embbFirst = false;
        }
        double bu = 0, be = 0;
        for (const auto& x : first)
        {
            (embbFirst ? be : bu) += x.second.second;
        }
        for (const auto& x : second)
        {
            (embbFirst ? bu : be) += x.second.second;
        }
        auto& acc = g_prbBytes[site];
        acc[0] += bu;
        acc[1] += be;
        (void)slotPeriod;
        return ret;
    }

    std::vector<Assignation> DoAssignBytesToUlLC(const std::unordered_map<uint8_t, LCGPtr>& ueLCG, uint32_t tbs) const override
    {
        std::vector<Assignation> ret;
        LcMap all = DataLcs(ueLCG, false);
        Fill(all, tbs); // uplink: plain round robin (= NrMacSchedulerLcRR)
        Emit(all, ret);
        return ret;
    }
};

class OodaSplitScheduler : public NrMacSchedulerTdmaQos
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid =
            TypeId("ns3::OodaSplitScheduler").SetParent<NrMacSchedulerTdmaQos>().AddConstructor<OodaSplitScheduler>();
        return tid;
    }

  protected:
    BeamSymbolMap AssignDLRBG(uint32_t symAvail, const ActiveUeMap& activeDl) const override
    {
        const uint16_t cell = GetCellId();
        auto& grant = g_prbFirstGrant[cell];
        grant.clear();
        const uint32_t b2Site = SiteOfCell(cell);
        if (g_olla)
        {
            B2Acc& a = g_b2Acc[b2Site]; // step 0: load accounting
            a.slots += 1;
            g_qrTick[b2Site].slots += 1; // patch_qrule.py
            g_cioAcc[b2Site].slots += 1; // patch_busy.py
            a.symAvail += symAvail;
            for (const auto& b : activeDl)
            {
                for (const auto& u : b.second)
                {
                    for (const auto& lcg : u.first->m_dlLCG)
                    {
                        for (const auto lcId : lcg.second->GetLCId())
                        {
                            const double x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);
                            (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? a.be : a.bu) += x;
                            QrTick& q = g_qrTick[b2Site]; // patch_qrule.py
                            if (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI)
                            {
                                q.be += x;
                            }
                            else if (x > 0.0)
                            {
                                q.hol = std::max(q.hol, static_cast<double>(lcg.second->GetLC(lcId)->m_rlcTransmissionQueueHolDelay));
                            }
                        }
                    }
                }
            }
        }
        auto b2Used = [&](const BeamSymbolMap& r) {
            if (g_olla)
            {
                for (const auto& x : r)
                {
                    g_b2Acc[b2Site].symUsed += x.second;
                }
            }
            return r;
        };
        const OodaPrb* sh = SplitFor(b2Site);
        if (!sh || sh->urllc + sh->embb <= 0.0 || symAvail == 0)
        {
            return b2Used(NrMacSchedulerTdmaQos::AssignDLRBG(symAvail, activeDl)); // no split in this cell
        }
        const bool embbFirst = sh->embbFirst;
        const double fShare = (embbFirst ? sh->embb : sh->urllc) / (sh->urllc + sh->embb);
        const std::vector<bool> mask = GetDlBitmask();
        const uint32_t nRbg = std::max<uint32_t>(1, static_cast<uint32_t>(std::count(mask.begin(), mask.end(), true)));
        auto usedSym = [&]() {
            uint32_t n = 0;
            for (const auto& b : activeDl)
            {
                for (const auto& u : b.second)
                {
                    n += u.first->m_dlRBG.size() / nRbg;
                }
            }
            return n;
        };
        ActiveUeMap p1, p2;
        std::map<uint16_t, uint32_t> firstBytes, secondBytes;
        for (const auto& b : activeDl)
        {
            for (const auto& u : b.second)
            {
                uint32_t bu = 0, be = 0;
                for (const auto& lcg : u.first->m_dlLCG)
                {
                    for (const auto lcId : lcg.second->GetLCId())
                    {
                        const uint32_t x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);
                        (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? be : bu) += x;
                    }
                }
                const uint32_t f = embbFirst ? be : bu;
                firstBytes[u.first->m_rnti] = f;
                secondBytes[u.first->m_rnti] = embbFirst ? bu : be;
                if (f > 0)
                {
                    p1[b.first].emplace_back(u.first, f);
                }
            }
        }
        const uint32_t sym1 = std::min<uint32_t>(symAvail, static_cast<uint32_t>(std::lround(fShare * symAvail)));
        if (sym1 > 0 && !p1.empty())
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(sym1, p1); // 1. first class, up to its share
        }
        for (const auto& b : activeDl)
        {
            for (const auto& u : b.second)
            {
                // bytes pass 1 actually serves for the first class (its symbols may carry more than that class needs)
                const uint32_t have = std::min(u.first->m_dlRBG.empty() ? 0u : u.first->m_dlTbSize, firstBytes[u.first->m_rnti]);
                grant[u.first->m_rnti] = have;
                const uint32_t sb = secondBytes[u.first->m_rnti];
                if (sb > 0)
                {
                    p2[b.first].emplace_back(u.first, have + sb);
                }
            }
        }
        uint32_t used = usedSym();
        if (used < symAvail && !p2.empty())
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(symAvail - used, p2); // 2. the other class
        }
        used = usedSym();
        if (used < symAvail)
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(symAvail - used, activeDl); // 3. work-conserving leftover
        }
        BeamSymbolMap ret;
        for (const auto& b : activeDl)
        {
            uint32_t n = 0;
            for (const auto& u : b.second)
            {
                n += u.first->m_dlRBG.size() / nRbg;
            }
            ret[b.first] = n;
        }
        return b2Used(ret);
    }

    void SortDlHarq(ActiveHarqMap* activeDlHarq) const override
    {
        if (!g_b2HarqOldest)
        {
            NrMacSchedulerTdmaQos::SortDlHarq(activeDlHarq); // 5G-LENA: largest first
            return;
        }
        for (auto& it : *activeDlHarq) // patch_b2.py: oldest first (closest to expiry), then fewer symbols
        {
            std::stable_sort(it.second.begin(), it.second.end(), [](const HarqVectorIterator& a, const HarqVectorIterator& b) {
                if (a->second.m_timer != b->second.m_timer)
                {
                    return a->second.m_timer > b->second.m_timer;
                }
                return a->second.m_dciElement->m_numSym < b->second.m_dciElement->m_numSym;
            });
        }
    }

    std::shared_ptr<DciInfoElementTdma> CreateDlDci(PointInFTPlane* spoint,
                                                    const std::shared_ptr<NrMacSchedulerUeInfo>& ueInfo,
                                                    uint32_t maxSym) const override
    {
        g_prbCurCell = GetCellId(); // the byte distribution that follows this DCI belongs to this vehicle
        g_prbCurRnti = ueInfo->m_rnti;
        return NrMacSchedulerTdmaQos::CreateDlDci(spoint, ueInfo, maxSym);
    }
};


/* ---------------------------------------------------------------- OFDMA scheduler option (patch_ofdma.py) */
static bool g_ofdma = false; // --ofdma=1

class OodaOfdmaScheduler : public NrMacSchedulerOfdmaQos
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid =
            TypeId("ns3::OodaOfdmaScheduler").SetParent<NrMacSchedulerOfdmaQos>().AddConstructor<OodaOfdmaScheduler>();
        return tid;
    }

  protected:
    BeamSymbolMap AssignDLRBG(uint32_t symAvail, const ActiveUeMap& activeDl) const override
    {
        const uint32_t b2Site = SiteOfCell(GetCellId());
        if (g_olla) // the same load accounting as OodaSplitScheduler (read-only)
        {
            B2Acc& a = g_b2Acc[b2Site];
            a.slots += 1;
            g_qrTick[b2Site].slots += 1;
            g_cioAcc[b2Site].slots += 1; // patch_busy.py
            a.symAvail += symAvail;
            for (const auto& b : activeDl)
            {
                for (const auto& u : b.second)
                {
                    for (const auto& lcg : u.first->m_dlLCG)
                    {
                        for (const auto lcId : lcg.second->GetLCId())
                        {
                            const double x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);
                            const bool embb = lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI;
                            (embb ? a.be : a.bu) += x;
                            QrTick& q = g_qrTick[b2Site];
                            if (embb)
                            {
                                q.be += x;
                            }
                            else if (x > 0.0)
                            {
                                q.hol = std::max(q.hol, static_cast<double>(lcg.second->GetLC(lcId)->m_rlcTransmissionQueueHolDelay));
                            }
                        }
                    }
                }
            }
        }
        BeamSymbolMap r = NrMacSchedulerOfdmaQos::AssignDLRBG(symAvail, activeDl);
        if (g_olla)
        {
            for (const auto& x : r)
            {
                g_b2Acc[b2Site].symUsed += x.second;
            }
        }
        return r;
    }
};

static void
LoadFastModel(const std::string& path)
{
    std::ifstream in(path);
    if (!in)
    {
        NS_FATAL_ERROR("cannot open --fastModel " << path);
    }
    std::string line;
    while (std::getline(in, line))
    {
        if (!line.empty() && line.back() == '\r')
        {
            line.pop_back();
        }
        std::stringstream ss(line);
        std::string key;
        std::getline(ss, key, ',');
        std::vector<std::string> f;
        std::string x;
        while (std::getline(ss, x, ','))
        {
            f.push_back(x);
        }
        if (key == "alpha" && !f.empty())
        {
            g_fmAlpha = std::stod(f[0]);
        }
        else if (key == "noise_mw" && !f.empty())
        {
            g_fmNoiseMw = std::stod(f[0]);
        }
        else if (key == "hyst" && !f.empty())
        {
            g_fmHyst = std::stod(f[0]);
        }
        else if (key == "load" && f.size() > 2)
        {
            const int c = f[0] == "embb" ? 1 : 0;
            g_fmLoadA[c] = std::stod(f[1]);
            g_fmLoadB[c] = std::stod(f[2]);
        }
        else if (key == "bandwidth_hz" && !f.empty())
        {
            g_fmBwHz = std::stod(f[0]);
        }
        else if (key == "cent")
        {
            g_fmCent.clear();
            for (const auto& v : f)
            {
                g_fmCent.push_back(std::stod(v));
            }
        }
        else if (key == "curve" && f.size() > 2)
        {
            std::vector<double> y;
            for (size_t j = 2; j < f.size(); ++j)
            {
                y.push_back(std::stod(f[j]));
            }
            g_fmLog[f[0] + ":" + f[1]] = y;
        }
    }
    if (g_fmCent.empty() || !g_fmLog.count("urllc-dl:0") || !g_fmLog.count("urllc-dl:1") || !g_fmLog.count("embb-dl:0") ||
        !g_fmLog.count("embb-dl:1"))
    {
        NS_FATAL_ERROR("--fastModel " << path << " lacks cent / curve lines");
    }
}

static double
FmLoss(const std::string& key, double sinr)
{
    const auto& y = g_fmLog[key];
    const auto& x = g_fmCent;
    if (sinr <= x.front())
    {
        return std::exp(y.front());
    }
    for (size_t b = 1; b < x.size() && b < y.size(); ++b)
    {
        if (sinr <= x[b])
        {
            const double f = (sinr - x[b - 1]) / (x[b] - x[b - 1]);
            return std::exp(y[b - 1] + f * (y[b] - y[b - 1]));
        }
    }
    return std::exp(y.back());
}

struct FastUe
{
    uint32_t s0;
    std::array<double, 12> g;
    double ru, re;
};

static double
FastCost(const std::vector<FastUe>& U, const std::vector<double>& off, uint32_t nS, double* embbRaw = nullptr)
{
    // pass 1: serving cell and SINR of every vehicle under 'off'; pass 2: cell load from them; pass 3: loss with load
    static std::vector<uint32_t> SV;
    static std::vector<double> SN;
    SV.resize(U.size());
    SN.resize(U.size());
    double air[12] = {0};
    double R[12], lin[12];
    for (size_t k = 0; k < U.size(); ++k)
    {
        const auto& u = U[k];
        double best = -1e9, tot = 0.0;
        uint32_t bj = u.s0;
        for (uint32_t j = 0; j < nS; ++j)
        {
            R[j] = u.g[j] + g_baseTx[j] + off[j];
            lin[j] = std::pow(10.0, R[j] / 10.0);
            tot += lin[j];
            if (R[j] > best)
            {
                best = R[j];
                bj = j;
            }
        }
        const uint32_t sv = (best > R[u.s0] + g_fmHyst) ? bj : u.s0;
        SV[k] = sv;
        SN[k] = 10.0 * std::log10(lin[sv] / (g_fmAlpha * (tot - lin[sv]) + g_fmNoiseMw));
        const double eff = std::max(std::log2(1.0 + std::pow(10.0, SN[k] / 10.0)), 0.05);
        air[sv] += (u.ru * 512.0 * 8.0 + u.re * 1200.0 * 8.0) / (g_fmBwHz * eff); // share of the cell's time this vehicle needs
    }
    double c = 0.0, eraw = 0.0;
    for (size_t k = 0; k < U.size(); ++k)
    {
        const auto& u = U[k];
        const uint32_t sv = SV[k];
        const bool ho = sv != u.s0;
        const double uc = std::min(std::max(air[sv], 0.15), 1.0) - 0.15;
        const double mu = std::exp(g_fmLoadA[0] + g_fmLoadB[0] * uc), me = std::exp(g_fmLoadA[1] + g_fmLoadB[1] * uc);
        const auto wi = g_fastW.find(sv);
        const double wu = wi == g_fastW.end() ? 1.0 : wi->second.first;
        const double we = wi == g_fastW.end() ? 1.0 : wi->second.second;
        const double le = u.re * FmLoss(ho ? "embb-dl:1" : "embb-dl:0", SN[k]) * me;
        c += wu * u.ru * FmLoss(ho ? "urllc-dl:1" : "urllc-dl:0", SN[k]) * mu + we * le;
        eraw += le;
    }
    if (embbRaw)
    {
        *embbRaw = eraw;
    }
    return c;
}

static void
FastTick(Time period)
{
    const double now = Simulator::Now().GetSeconds();
    const uint32_t nS = std::min<uint32_t>(std::min<uint32_t>(N_SITES, 12u), g_baseTx.size());
    std::vector<FastUe> U;
    for (uint32_t i = 0; i < g_gain.size() && i < g_ctx.ids.size(); ++i)
    {
        const auto ti = g_traj.find(g_ctx.ids[i]);
        if (ti == g_traj.end() || now < ti->second.front().t || now >= ti->second.back().t)
        {
            continue; // not on the road
        }
        const uint32_t s0 = ServingSite(i);
        if (s0 >= nS || g_gain[i][s0] < -199.0 || now - g_gainT[i][s0] > 1.0)
        {
            continue; // no fresh report from its serving cell
        }
        FastUe u;
        u.s0 = s0;
        u.g = g_gain[i];
        u.ru = i < g_ueRate.size() ? g_ueRate[i] : 0.0;
        u.re = g_embbPps;
        U.push_back(u);
    }
    std::vector<double> off = g_fastOff;
    const double c0 = (U.empty() || g_fmCent.empty()) ? 0.0 : FastCost(U, off, nS); // slot-only mode has no model
    double c1 = c0;
    uint32_t nch = 0;
    if (g_fastMode == 2 && !U.empty())
    {
        static const double LEV[5] = {0.0, -3.0, -6.0, -9.0, -12.0};
        const std::vector<double> zero(off.size(), 0.0);
        double eRef = 0.0;
        FastCost(U, zero, nS, &eRef); // eMBB prediction with every cell at default power
        auto eval = [&](const std::vector<double>& o, double& c) {
            double e = 0.0;
            c = FastCost(U, o, nS, &e);
            return g_fastEmbbGuard == 0 || e <= eRef * (1.0 + 1e-9);
        };
        double cCur = 0.0;
        bool okCur = eval(off, cCur);
        // 2: every cut must still beat default (same configuration, this cell at default) by the margin
        for (uint32_t s = 0; s < nS; ++s)
        {
            if (off[s] >= 0.0 || now - g_fastLast[s] < g_fastHoldMs / 1000.0)
            {
                continue;
            }
            std::vector<double> o2 = off;
            o2[s] = 0.0;
            double c2 = 0.0;
            const bool ok2 = eval(o2, c2);
            if (ok2 && (!okCur || !(cCur < c2 * (1.0 - g_fastMargin))))
            {
                off = o2;
                cCur = c2;
                okCur = ok2;
            }
        }
        // new cuts: allowed settings only, margin over the current configuration
        for (int sweep = 0; sweep < 2; ++sweep)
        {
            for (uint32_t s = 0; s < nS; ++s)
            {
                if (now - g_fastLast[s] < g_fastHoldMs / 1000.0)
                {
                    continue;
                }
                double bestL = off[s], bestC = cCur;
                bool bestOk = okCur;
                for (double L : LEV)
                {
                    if (L < g_fastMinOff - 1e-9 || std::fabs(L - off[s]) < 1e-9)
                    {
                        continue;
                    }
                    std::vector<double> o2 = off;
                    o2[s] = L;
                    double c = 0.0;
                    const bool ok = eval(o2, c);
                    if (ok && (!bestOk || c < bestC * (1.0 - g_fastMargin)))
                    {
                        bestC = c;
                        bestL = L;
                        bestOk = true;
                    }
                }
                if (std::fabs(bestL - off[s]) > 1e-9)
                {
                    off[s] = bestL;
                    cCur = bestC;
                    okCur = bestOk;
                }
            }
        }
        c1 = cCur;
        for (uint32_t s = 0; s < nS; ++s)
        {
            if (std::fabs(off[s] - g_fastOff[s]) > 1e-9)
            {
                g_fastOff[s] = off[s];
                g_fastLast[s] = now;
                SetSiteTx(s, g_baseTx[s] + off[s]);
                nch++;
                g_fastChanges++;
            }
        }
    }
    g_fastLog << now + g_tOffset << "," << U.size() << "," << c0 << "," << c1 << "," << nch;
    for (uint32_t s = 0; s < nS; ++s)
    {
        g_fastLog << "," << g_fastOff[s];
    }
    g_fastLog << "\n";
    Simulator::Schedule(period, &FastTick, period);
}

static void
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
{
    static const auto wall0 = std::chrono::steady_clock::now();
    std::cout << "sim t=" << we << " s   wall="
              << std::chrono::duration<double>(std::chrono::steady_clock::now() - wall0).count()
              << " s" << std::endl;
    g_ctx.monitor->CheckForLostPackets();
    std::map<Ipv4Address, uint32_t> ipToUe;
    for (uint32_t i = 0; i < g_ctx.ueIp.size(); ++i)
    {
        ipToUe[g_ctx.ueIp[i]] = i;
    }
    struct Cell
    {
        uint32_t ues = 0;
        uint64_t txB = 0, rxB = 0;
        uint32_t txP = 0, rxP = 0;
        double sinrSum = 0.0, rsrpSum = 0.0; // dB averages over attached UEs
        uint32_t sinrN = 0, rsrpN = 0, ho = 0;
    };
    g_camRx.assign(g_ctx.ids.size(), 0.0);
    if (g_mc)
    {
        static std::map<FlowId, std::array<double, 6>> prevCls; // txP, rxP, txB, rxB, delaySum, jitterSum (patch_jitter.py)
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
                else if (t.destinationPort == 13000 + i)
                {
                    cls = "embb";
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
            const double jit = fs.jitterSum.GetSeconds() - pv[5]; // patch_jitter.py
            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds(),
                  fs.jitterSum.GetSeconds()};
            if (cls == "urllc" && dir == "ul" && i < g_camRx.size())
            {
                g_camRx[i] += rxP; // status messages that reached the network
            }
            if (txP <= 0)
            {
                continue;
            }
            const double lost = txP > rxP ? txP - rxP : 0.0;
            g_cls << g_ctx.ids[i] << "," << ws + g_tOffset << "," << we + g_tOffset << "," << cls << "," << dir << "," << txP << ","
                  << rxP << "," << lost << "," << 100.0 * lost / txP << "," << (rxP > 0 ? 1000.0 * dly / rxP : 0.0) << ","
                  << rxB * 8.0 / (we - ws) / 1e6 << "," << ServingSite(i) << "," << (we <= g_warmup ? 1 : 0) << ","
                  << (rxP > 1 ? 1000.0 * jit / rxP : 0.0) << "\n"; // mean_jitter_ms (patch_jitter.py)
        }
    }
    if (g_prbOn)
    {
        for (uint32_t st = 0; st < N_SITES; ++st)
        {
            const auto sh = g_prb.find(st);
            const auto by = g_prbBytes.find(st);
            const double bu = by == g_prbBytes.end() ? 0.0 : by->second[0], be = by == g_prbBytes.end() ? 0.0 : by->second[1];
            g_prbLog << ws + g_tOffset << "," << we + g_tOffset << "," << st << ","
                     << (sh == g_prb.end() ? 1 : 0) << "," << (sh == g_prb.end() ? 0.0 : sh->second.urllc) << ","
                     << (sh == g_prb.end() ? 0.0 : sh->second.embb) << "," << (sh == g_prb.end() ? 0.0 : sh->second.mmtc) << ","
                     << (sh != g_prb.end() && sh->second.embbFirst ? "embb" : "urllc") << "," << bu << "," << be << ","
                     << (bu + be > 0 ? be / (bu + be) : 0.0) << "\n";
        }
        g_prbLog.flush();
        g_prbBytes.clear();
    }
    if (g_nbrOn)
    {
        for (uint32_t i = 0; i < g_nbr.size(); ++i)
        {
            const uint32_t sv = ServingSite(i);
            for (const auto& kv : g_nbr[i])
            {
                const auto st = g_ctx.cellToSite.find(kv.first);
                if (st == g_ctx.cellToSite.end() || kv.second.second == 0)
                {
                    continue;
                }
                g_nbrLog << g_ctx.ids[i] << "," << ws + g_tOffset << "," << we + g_tOffset << "," << st->second << ","
                         << 10.0 * std::log10(kv.second.first / kv.second.second) << "," << kv.second.second << ","
                         << (sv == st->second ? 1 : 0) << "," << (st->second < g_curTx.size() ? g_curTx[st->second] : 0.0) << ","
                         << (we <= g_warmup ? 1 : 0) << "\n";
            }
            g_nbr[i].clear();
        }
        g_nbrLog.flush();
    }
    std::ostringstream ueReq; // per-vehicle lines for the controller
    std::vector<Cell> cells(N_SITES);

    for (const auto& kv : g_ctx.monitor->GetFlowStats())
    {
        Ipv4FlowClassifier::FiveTuple t = g_ctx.classifier->FindFlow(kv.first);
        if (t.sourceAddress != g_ctx.remoteHost || !ipToUe.count(t.destinationAddress))
        {
            continue;
        }
        const uint32_t i = ipToUe[t.destinationAddress];
        if (g_mc && t.destinationPort != 9000 + i)
        {
            continue; // other classes are reported in _class_5s.csv; this file keeps the URLLC downlink flow
        }
        const FlowMonitor::FlowStats& s = kv.second;
        Prev& p = g_ctx.prev[kv.first];

        const uint32_t txP = s.txPackets - p.txP;
        const uint32_t rxP = s.rxPackets - p.rxP;
        const uint64_t txB = s.txBytes - p.txB;
        const uint64_t rxB = s.rxBytes - p.rxB;
        const double dly = s.delaySum.GetSeconds() - p.delay;
        const double jit = s.jitterSum.GetSeconds() - p.jitter;
        p.txP = s.txPackets;
        p.rxP = s.rxPackets;
        p.txB = s.txBytes;
        p.rxB = s.rxBytes;
        p.delay = s.delaySum.GetSeconds();
        p.jitter = s.jitterSum.GetSeconds();

        if (txP == 0)
        {
            continue; // vehicle not transmitting in this window
        }
        const uint32_t lost = txP > rxP ? txP - rxP : 0;
        const double loss = 100.0 * lost / txP;
        const double thr = rxB * 8.0 / (we - ws) / 1e6;
        const double mdly = rxP ? 1000.0 * dly / rxP : 0.0;
        const double mjit = rxP > 1 ? 1000.0 * jit / rxP : 0.0;

        UeWin& w = g_ueWin[i];
        const double rsrp = w.rn ? 10.0 * std::log10(w.rsrpSum / w.rn) : std::nan("");
        const double sinr = w.n ? 10.0 * std::log10(w.sinrSum / w.n) : std::nan("");
        if (g_obsAll && i < g_obsCap.size()) // patch_obs.py: keep this window's values for the all-vehicle report
        {
            g_obsCap[i].on = true;
            g_obsCap[i].rsrp = rsrp;
            g_obsCap[i].sinr = sinr;
            g_obsCap[i].ho = w.ho;
        }
        const Vector pos = DynamicCast<MobilityModel>(g_ctx.ueDevs.Get(i)->GetNode()->GetObject<MobilityModel>())->GetPosition();
        const uint32_t site = ServingSite(i);

        g_ctx.ue << g_ctx.ids[i] << "," << i << "," << ws + g_tOffset << "," << we + g_tOffset << "," << txP << "," << rxP
                 << "," << lost << "," << loss << "," << thr << "," << mdly << "," << mjit << ","
                 << txB << "," << rxB << "," << site << "," << w.ho << "," << rsrp << "," << sinr
                 << "," << pos.x << "," << pos.y << ","
                 << ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << ","
                 << ScalarAt(g_traj.at(g_ctx.ids[i]), we, true) << "," << (we <= g_warmup ? 1 : 0) << "\n";
        const uint32_t hoCnt = w.ho;
        if (!g_ctrlDir.empty())
        {
            ueReq << g_ctx.ids[i] << "," << site << "," << txP << "," << rxP << "," << loss << "," << mdly << "," << rsrp << ","
                  << sinr << "," << pos.x << "," << pos.y << "," << hoCnt << "," << mjit << "," << txB << "," << rxB << ","
                  << ScalarAt(g_traj.at(g_ctx.ids[i]), we, false) << "," << (i < g_obsCap.size() ? (g_obsCap[i].prio = PrioDelta(i)) : PrioDelta(i)) << "," << (i < g_camRx.size() ? g_camRx[i] : 0.0) << "," << (g_emIds.count(g_ctx.ids[i]) ? "emergency" : "none") << "\n";
        }
        w = UeWin();

        if (site < N_SITES)
        {
            cells[site].ues++;
            cells[site].txB += txB;
            cells[site].rxB += rxB;
            cells[site].txP += txP;
            cells[site].rxP += rxP;
            if (std::isfinite(sinr))
            {
                cells[site].sinrSum += sinr;
                cells[site].sinrN++;
            }
            if (std::isfinite(rsrp))
            {
                cells[site].rsrpSum += rsrp;
                cells[site].rsrpN++;
            }
            cells[site].ho += hoCnt;
        }
    }
    if (g_obsAll && !g_ctrlDir.empty()) // patch_obs.py: every vehicle, every flow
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
    for (uint32_t c = 0; c < N_SITES; ++c)
    {
        const Cell& k = cells[c];
        g_ctx.cell << c << "," << ws + g_tOffset << "," << we + g_tOffset << "," << k.ues << "," << k.txP << "," << k.rxP
                   << "," << (k.txP ? 100.0 * (k.txP > k.rxP ? k.txP - k.rxP : 0) / k.txP : 0.0)
                   << "," << k.rxB * 8.0 / (we - ws) / 1e6 << "," << (we <= g_warmup ? 1 : 0) << "\n";
    }
    g_ctx.ue.flush(); // partial results survive a crash or Ctrl-C
    g_ctx.cell.flush();
    if (!g_ctrlDir.empty())
    {
        const uint32_t k = g_ctrlK++;
        char base[64];
        std::snprintf(base, sizeof(base), "req_%04u", k);
        const std::string b(base);
        {
            std::ofstream cf(CtrlPath(b + "_cell.tmp"));
            cf << std::fixed << std::setprecision(4)
               << "k,t_start,t_end,cell,tx_dbm,ues,tx_packets,rx_packets,loss_pct,thr_mbps,mean_sinr_db,mean_rsrp_dbm,handovers,warmup\n";
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                const Cell& q = cells[c];
                cf << k << "," << ws + g_tOffset << "," << we + g_tOffset << "," << c << "," << (c < g_curTx.size() ? g_curTx[c] : 0.0)
                   << "," << q.ues << "," << q.txP << "," << q.rxP << ","
                   << (q.txP ? 100.0 * (q.txP > q.rxP ? q.txP - q.rxP : 0) / q.txP : 0.0) << "," << q.rxB * 8.0 / (we - ws) / 1e6 << ","
                   << (q.sinrN ? q.sinrSum / q.sinrN : std::nan("")) << "," << (q.rsrpN ? q.rsrpSum / q.rsrpN : std::nan("")) << ","
                   << q.ho << "," << (we <= g_warmup ? 1 : 0) << "\n";
            }
        }
        {
            std::ofstream uf(CtrlPath(b + "_ue.tmp"));
            uf << "vehicle_id,cell,tx_packets,rx_packets,loss_pct,mean_delay_ms,rsrp_dbm,sinr_db,x,y,handovers,mean_jitter_ms,tx_bytes,rx_bytes,speed_mps,prio_pkts,cam_rx,cam_role" << (g_obsAll ? ",class\n" + g_obsReq : "\n" + ueReq.str()); // patch_obs.py
        }
        std::rename(CtrlPath(b + "_cell.tmp").c_str(), CtrlPath(b + "_cell.csv").c_str());
        std::rename(CtrlPath(b + "_ue.tmp").c_str(), CtrlPath(b + "_ue.csv").c_str());
        {
            std::ofstream lf(CtrlPath(b + "_load.tmp")); // patch_cio.py: load per site for the loop
            lf << std::fixed << std::setprecision(3) << "site,vehicles,embb_q_bytes,urllc_hol_ms_max,cio_db,busy_slot_share\n"; // patch_busy.py
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                const CioAcc& ca = g_cioAcc[c];
                lf << c << "," << (ca.ticks > 0 ? ca.veh / ca.ticks : 0.0) << "," << (ca.ticks > 0 ? ca.be / ca.ticks : 0.0) << "," << ca.holMax << ","
                   << (g_cio.count(c) ? g_cio[c] : 0.0) << ","
                   << (ca.ticks > 0 && g_dlSlotsPerMs > 0 ? ca.slots / (g_dlSlotsPerMs * ca.ticks * 100.0) : 0.0) << "\n"; // busy_slot_share (patch_busy.py)
            }
        }
        std::rename(CtrlPath(b + "_load.tmp").c_str(), CtrlPath(b + "_load.csv").c_str());
        for (const auto& [st, ca] : g_cioAcc) // patch_obs.py: busy sites for exploration
        {
            g_cioLastVeh[st] = ca.ticks > 0 ? ca.veh / ca.ticks : 0.0;
        }
        g_cioAcc.clear();
        {
            std::ofstream rf(CtrlPath(b + ".ready"));
            rf << we + g_tOffset << "\n";
        }
        const int nch = g_ctrlNoWait ? 0 : CtrlWaitApply(k); // patch_obs.py: data runs do not wait for a loop
        if (g_cioExplore > 0) // patch_obs.py: offset exploration for training data
        {
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                const bool busy = g_cioLastVeh.count(c) && g_cioLastVeh[c] >= EXPLORE_MIN_VEH && (g_expSites.empty() || g_expSites.count(c));
                if (!busy)
                {
                    g_cio.erase(c);
                    g_expHold[c] = 0;
                    continue;
                }
                if (g_expHold[c] <= 0)
                {
                    g_cio[c] = -3.0 * static_cast<double>(g_expRng() % 4);
                    g_expHold[c] = g_expHoldMin + static_cast<int>(g_expRng() % static_cast<uint32_t>(g_expHoldMax - g_expHoldMin + 1));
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
        if (g_cioCtrl) // patch_cio.py: the loop's offsets for the next window
        {
            char cb[64];
            std::snprintf(cb, sizeof(cb), "cio_%04u.csv", k);
            std::ifstream cin_(CtrlPath(cb));
            if (cin_)
            {
                g_cio.clear();
                std::string cl;
                std::getline(cin_, cl); // header
                while (std::getline(cin_, cl))
                {
                    if (!cl.empty() && cl.back() == '\r')
                    {
                        cl.pop_back();
                    }
                    const auto comma = cl.find(',');
                    if (comma != std::string::npos && comma + 1 < cl.size())
                    {
                        g_cio[(uint32_t)std::stoul(cl.substr(0, comma))] = std::stod(cl.substr(comma + 1));
                    }
                }
                CioApply();
            }
            for (uint32_t c = 0; c < N_SITES; ++c)
            {
                g_cioLog << k << "," << we + g_tOffset << "," << c << "," << (g_cio.count(c) ? g_cio[c] : 0.0) << "\n";
            }
            g_cioLog.flush();
        }
        std::cout << "ctrl k=" << k << " t=" << we + g_tOffset << " changed " << nch << " site(s)" << (g_prioOn ? ", priority cells " + std::to_string(g_prioCells.size()) : std::string()) << (g_uePowOn ? ", vehicle-power sites " + std::to_string(g_uePow.size()) : std::string()) << (g_prbOn ? ", split sites " + std::to_string(g_prb.size()) : std::string()) << std::endl;
    }
}

/* --------------------------------------------------------------------- main */
int
main(int argc, char* argv[])
{
    std::string trajFile = "traj_S3.csv";
    std::string situation = "S3";
    std::string outPrefix;
    double freq = 5.9e9, bw = 20e6;
    double txMacro = 37.0, txRsu = 30.0; // PLACEHOLDERS (ASSUMPTIONS M-section)
    uint32_t packetSize = 512, packetRate = 100, maxVehicles = 0;
    uint32_t gnbRows = 8, gnbCols = 8, ueRows = 2, ueCols = 2;
    double hysteresisDb = 3.0, tttMs = 256.0, mobilityMs = 100.0;
    bool prioSched = false;
    bool multiClass = false, uePowCtrl = false, prbSplit = false;
    double ueTxPower = -1.0; // < 0: keep the 5G-LENA default (2 dBm)
    double embbRate = 1e6, mmtcRate = 10.0, camRate = 10.0;
    uint32_t embbPkt = 1200, mmtcPkt = 200, camPkt = 300;
    uint32_t numerology = 0, percPkt = 1600;
    std::string tddPattern; // patch_tdd.py: empty = 5G-LENA default (all flexible)
    double percRate = 10.0;
    bool handover = true;
    double stopTime = 0.0;
    bool radioTraces = true;
    uint32_t srsPeriodicity = 0;
    double tStart = 0.0, tEnd = 0.0, warmup = 0.0;
    std::string ambId; // empty = no ambulance behaviour (S1-S3, S5, S6 unchanged)
    std::string emergencyIds; // comma-separated emergency vehicles (patch_emerg.py)
    std::string fastModel;    // --fastModel (patch_fast.py)
    double alertRadius = 300.0, alertRate = 150.0, ambRate = 200.0;
    std::string powerSchedule; // empty = fixed TxPower (default behaviour)
    std::string ctrlDir;       // empty = no closed loop
    double ctrlTimeout = 7200.0;

    CommandLine cmd(__FILE__);
    cmd.AddValue("trajFile", "traj.csv from fcd_to_traj.py", trajFile);
    cmd.AddValue("situation", "label used in output file names", situation);
    cmd.AddValue("outPrefix", "output prefix (default indore_<situation>)", outPrefix);
    cmd.AddValue("frequency", "carrier Hz", freq);
    cmd.AddValue("bandwidth", "Hz", bw);
    cmd.AddValue("txMacro", "site 0 TX power dBm", txMacro);
    cmd.AddValue("txRsu", "sites 1..11 TX power dBm", txRsu);
    cmd.AddValue("packetSize", "bytes", packetSize);
    cmd.AddValue("packetRate", "packets/s per UE", packetRate);
    cmd.AddValue("maxVehicles", "0 = all; else first N (for quick tests)", maxVehicles);
    cmd.AddValue("gnbRows", "gNB antenna rows", gnbRows);
    cmd.AddValue("gnbCols", "gNB antenna cols", gnbCols);
    cmd.AddValue("stopTime", "stop early (s) for speed tests; 0 = full run", stopTime);
    cmd.AddValue("nSites", "use only the first N sites (1..12)", N_SITES);
    cmd.AddValue("fastMode", "per-tick fast layer: 0 off, 1 slot only (log), 2 calibrated model controller", g_fastMode);
    cmd.AddValue("fastTickMs", "fast layer tick (ms)", g_fastTickMs);
    cmd.AddValue("fastHoldMs", "minimum time between power changes of one cell (ms)", g_fastHoldMs);
    cmd.AddValue("fastMargin", "relative predicted improvement needed for a change", g_fastMargin);
    cmd.AddValue("fastSettleMs", "v2: ignore a cell's reports this long after its power changed (ms)", g_fastSettleMs);
    cmd.AddValue("fastEmbbGuard", "v2: 1 = no setting with predicted eMBB loss above all-default", g_fastEmbbGuard);
    cmd.AddValue("fastMinOff", "deepest power cut allowed (dB below default)", g_fastMinOff);
    cmd.AddValue("fastModel", "calibrated model file (fast_model.csv)", fastModel);
    cmd.AddValue("olla", "1 = standard outer-loop link adaptation, target BLER 10 % (patch_la.py)", g_olla);
    cmd.AddValue("laCtrl", "1 = controller: 1 % target for protected vehicles (needs --olla=1; patch_la.py)", g_laCtrl);
    cmd.AddValue("urllcFirst", "1 = busy sites (>=5 vehicles) serve URLLC first, 3:1 (patch_b2.py; needs --olla=1)", g_b2UrllcFirst);
    cmd.AddValue("harqOldest", "1 = DL HARQ retransmissions oldest first (patch_b2.py; needs --olla=1)", g_b2HarqOldest);
    cmd.AddValue("laBusyT", "OLLA target BLER in busy sites, 0 = off (patch_b2.py; needs --olla=1)", g_b2BusyT);
    cmd.AddValue("rlcBuf", "RLC UM transmit buffer bytes for every bearer, 0 = default 10240 (patch_b2.py)", g_b2RlcBuf);
    cmd.AddValue("tddPattern", "gNB TDD slot pattern, e.g. DL|DL|DL|F|UL| (empty = all flexible; patch_tdd.py)", tddPattern);
    cmd.AddValue("profile", "0 = P0 (every vehicle all classes), 1 = P1 (one class per vehicle; patch_p1.py)", g_profile);
    cmd.AddValue("numerology", "gNB numerology (default 0)", numerology);
    cmd.AddValue("percPkt", "P1 eMBB uplink perception packet bytes", percPkt);
    cmd.AddValue("percRate", "P1 eMBB uplink perception packets/s", percRate);
    cmd.AddValue("ulDiag", "1 = uplink diagnostics, read-only: <outPrefix>_ul_tb.csv, _ul_veh_5s.csv (patch_uldiag.py)", g_ulDiag);
    cmd.AddValue("ulOlla", "1 = uplink OLLA, same target/step as the DL OLLA (needs patch_ulolla_nr.py)", g_ulOlla);
    cmd.AddValue("ufAll", "1 = fixed arm: URLLC first (3:1) in every site, always (patch_qrule.py; needs --olla=1)", g_ufAll);
    cmd.AddValue("qRule", "1 = rule R0: URLLC first per site when eMBB queue > 4 KB or URLLC HOL > 50 ms (patch_qrule.py; needs --olla=1)", g_qRule);
    cmd.AddValue("cioCtrl", "1 = handover cell offsets per site from the loop (cio_KKKK.csv; needs --ctrlDir; patch_cio.py)", g_cioCtrl);
    cmd.AddValue("cioFixed", "CHECK arm: fixed handover cell offsets, e.g. 0:-9 (site:dB, comma separated; patch_cio.py)", g_cioFixed);
    cmd.AddValue("ofdma", "1 = OFDMA QoS scheduler instead of TDMA QoS (patch_ofdma.py; needs --prioSched=1)", g_ofdma);
    cmd.AddValue("obsAll", "1 = req_KKKK_ue.csv lists every vehicle, all flows summed, plus its class (patch_obs.py)", g_obsAll);
    cmd.AddValue("ctrlNoWait", "1 = write req_ files but do not wait for a loop: data runs (patch_obs.py)", g_ctrlNoWait);
    cmd.AddValue("cioExplore", "SEED > 0 = random handover offsets at busy sites, for training data (patch_obs.py)", g_cioExplore);
    cmd.AddValue("expSites", "with --cioExplore: explore only these sites, e.g. 0,2 (patch_explore2.py)", g_expSitesStr);
    cmd.AddValue("expHoldMin", "with --cioExplore: shortest hold, windows (default 2)", g_expHoldMin);
    cmd.AddValue("expHoldMax", "with --cioExplore: longest hold, windows (default 6)", g_expHoldMax);
    cmd.AddValue("diag", "1 = loss diagnostics: <outPrefix>_diag_*.csv (patch_diag.py; read-only)", g_diag);
    cmd.AddValue("nbrLog", "1 = log every cell's RSRP per vehicle per window (<outPrefix>_nbr_5s.csv)", g_nbrOn);
    cmd.AddValue("radioTraces", "log RSRP/SINR (SINR trace fires every slot)", radioTraces);
    cmd.AddValue("srsPeriodicity", "SRS period in slots (0 = 5G-LENA default 80); try 160/320 if SRS-state crash", srsPeriodicity);
    cmd.AddValue("ambulanceId", "vehicle_id of the ambulance; enables the S4 alert-traffic rule", ambId);
    cmd.AddValue("emergencyIds", "comma-separated emergency vehicle ids (from the route files by vehicle class: emergency_ids.py)", emergencyIds);
    cmd.AddValue("alertRadius", "m: vehicles this close to the ambulance send at alertRate", alertRadius);
    cmd.AddValue("alertRate", "packets/s inside the alert zone", alertRate);
    cmd.AddValue("ambRate", "packets/s sent by the ambulance itself", ambRate);
    cmd.AddValue("powerSchedule", "csv t_start,site,tx_dbm: per-site TX power changes at window starts (SUMO time)", powerSchedule);
    cmd.AddValue("ctrlDir", "closed loop: folder for req_/resp_ files (empty = off)", ctrlDir);
    cmd.AddValue("ctrlTimeout", "closed loop: max wall seconds to wait for a reply", ctrlTimeout);
    cmd.AddValue("tStart", "chunk start in SUMO time (s); only vehicles present in [tStart,tEnd] are simulated", tStart);
    cmd.AddValue("tEnd", "chunk end in SUMO time (s); 0 = until the trace ends", tEnd);
    cmd.AddValue("warmup", "seconds at chunk start flagged warmup=1 (attach transient)", warmup);
    cmd.AddValue("handover", "enable X2 + A3 handover", handover);
    cmd.AddValue("hysteresisDb", "A3 hysteresis", hysteresisDb);
    cmd.AddValue("tttMs", "A3 time-to-trigger ms", tttMs);
    cmd.AddValue("mobilityMs", "UE position update period ms", mobilityMs);
    cmd.AddValue("multiClass", "1 = add eMBB downlink, mMTC uplink and URLLC uplink flows per vehicle", multiClass);
    cmd.AddValue("embbRate", "eMBB downlink bit/s per vehicle", embbRate);
    cmd.AddValue("embbPkt", "eMBB packet bytes", embbPkt);
    cmd.AddValue("mmtcRate", "mMTC uplink packets/s per vehicle", mmtcRate);
    cmd.AddValue("mmtcPkt", "mMTC packet bytes", mmtcPkt);
    cmd.AddValue("camRate", "URLLC uplink packets/s per vehicle", camRate);
    cmd.AddValue("camPkt", "URLLC uplink packet bytes", camPkt);
    cmd.AddValue("ueTxPower", "vehicle transmit power dBm for all vehicles (default: 5G-LENA default)", ueTxPower);
    cmd.AddValue("prbSplit", "1 = per-class downlink resource split per cell from prb_KKKK.csv (needs prioSched=1, multiClass=1)", prbSplit);
    cmd.AddValue("uePowCtrl", "1 = vehicle transmit power per serving site from uepow_KKKK.csv", uePowCtrl);
    cmd.AddValue("prioSched", "1 = QoS scheduler + 5QI-75 priority flow for emergency traffic in cells listed in prio_KKKK.csv", prioSched);
    cmd.Parse(argc, argv);
    if (g_ulOlla)
    {
        Config::SetDefault("ns3::NrMacSchedulerNs3::UlOllaEnabled", BooleanValue(true)); // [NR-API] patch_ulolla_nr.py
        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaTargetBler", DoubleValue(0.10));  // same as the DL OLLA
    }
    if ((g_b2UrllcFirst || g_b2HarqOldest || g_b2BusyT > 0.0) && !g_olla)
    {
        NS_FATAL_ERROR("--urllcFirst/--harqOldest/--laBusyT need --olla=1");
    }
    if (g_b2RlcBuf > 0)
    {
        Config::SetDefault("ns3::NrRlcUm::MaxTxBufferSize", UintegerValue(g_b2RlcBuf));
    }
    if (g_laCtrl && !g_olla)
    {
        NS_FATAL_ERROR("--laCtrl=1 needs --olla=1");
    }
    if (g_olla)
    {
        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaEnabled", BooleanValue(true)); // [NR-API] patch_olla_nr.py
        Config::SetDefault("ns3::NrMacSchedulerNs3::OllaTargetBler", DoubleValue(LA_T_DEFAULT));
    }
    N_SITES = std::max(1u, std::min(N_SITES, 12u));
    g_mc = multiClass;
    g_uePowOn = uePowCtrl;
    {
        std::stringstream es(emergencyIds);
        std::string e;
        while (std::getline(es, e, ','))
        {
            if (!e.empty())
            {
                g_emIds.insert(e);
            }
        }
        if (!ambId.empty())
        {
            g_emIds.insert(ambId);
        }
    }
    if (prbSplit && (!prioSched || !multiClass))
    {
        NS_FATAL_ERROR("--prbSplit=1 needs --prioSched=1 and --multiClass=1");
    }
    g_prbOn = prbSplit;
    if (srsPeriodicity > 0)
    {
        Config::SetDefault("ns3::NrMacSchedulerSrsDefault::StartingPeriodicity", UintegerValue(srsPeriodicity)); // [NR-API]
    }
    if (outPrefix.empty())
    {
        outPrefix = "indore_" + situation;
    }

    g_tOffset = tStart;
    g_warmup = warmup;
    if (!LoadTraj(trajFile, maxVehicles, tStart, tEnd))
    {
        return 1;
    }
    std::vector<std::string> ids;
    double endT = 0.0;
    for (const auto& kv : g_traj)
    {
        ids.push_back(kv.first);
        endT = std::max(endT, kv.second.back().t);
    }
    const uint32_t nUe = ids.size();
    double simEnd = endT + 1.0;
    if (stopTime > 0.0)
    {
        simEnd = std::min(simEnd, stopTime);
    }
    std::cout << "Vehicles " << nUe << ", sites " << N_SITES << ", sim end " << simEnd << " s\n";

    NodeContainer gnbNodes, ueNodes;
    gnbNodes.Create(N_SITES);
    ueNodes.Create(nUe);

    Ptr<NrHelper> nrHelper = CreateObject<NrHelper>();
    Ptr<NrPointToPointEpcHelper> epcHelper = CreateObject<NrPointToPointEpcHelper>();
    nrHelper->SetEpcHelper(epcHelper);

    /* remote host + internet (as in the S1 script) */
    Ptr<Node> pgw = epcHelper->GetPgwNode();
    NodeContainer rhc;
    rhc.Create(1);
    Ptr<Node> remoteHost = rhc.Get(0);
    InternetStackHelper internet;
    internet.Install(remoteHost);
    internet.Install(ueNodes);
    PointToPointHelper p2ph;
    p2ph.SetDeviceAttribute("DataRate", DataRateValue(DataRate("100Gb/s")));
    p2ph.SetChannelAttribute("Delay", TimeValue(MilliSeconds(1)));
    NetDeviceContainer inetDevs = p2ph.Install(pgw, remoteHost);
    Ipv4AddressHelper ipv4h;
    ipv4h.SetBase("1.0.0.0", "255.0.0.0");
    Ipv4InterfaceContainer inetIf = ipv4h.Assign(inetDevs);
    Ipv4StaticRoutingHelper rh;
    rh.GetStaticRouting(remoteHost->GetObject<Ipv4>())
        ->AddNetworkRouteTo(Ipv4Address("7.0.0.0"), Ipv4Mask("255.0.0.0"), 1);

    /* mobility */
    Ptr<ListPositionAllocator> gpos = CreateObject<ListPositionAllocator>();
    for (uint32_t k = 0; k < N_SITES; ++k)
    {
        gpos->Add(Vector(SITES[k][0], SITES[k][1], 25.0));
    }
    MobilityHelper gm;
    gm.SetPositionAllocator(gpos);
    gm.SetMobilityModel("ns3::ConstantPositionMobilityModel");
    gm.Install(gnbNodes);

    MobilityHelper um;
    um.SetMobilityModel("ns3::ConstantVelocityMobilityModel");
    um.Install(ueNodes);
    for (uint32_t i = 0; i < nUe; ++i)
    {
        Ptr<ConstantVelocityMobilityModel> m = ueNodes.Get(i)->GetObject<ConstantVelocityMobilityModel>();
        const Traj* tr = &g_traj.at(ids[i]);
        m->SetPosition(PosAt(*tr, 0.0));
        m->SetVelocity(VelAt(*tr, 0.0));
        Simulator::Schedule(Seconds(0.0), &MoveUe, m, tr, MilliSeconds(mobilityMs));
    }

    /* band + channel (unchanged from S1 script) */
    CcBwpCreator ccBwp;
    CcBwpCreator::SimpleOperationBandConf bandConf(freq, bw, 1);
    OperationBandInfo band = ccBwp.CreateOperationBandContiguousCc(bandConf);
    Ptr<NrChannelHelper> ch = CreateObject<NrChannelHelper>();
    ch->ConfigureFactories("UMi", "Default", "ThreeGpp");
    ch->SetChannelConditionModelAttribute("UpdatePeriod", TimeValue(MilliSeconds(0)));
    ch->SetPathlossAttribute("ShadowingEnabled", BooleanValue(false));
    ch->AssignChannelsToBands({band});

    nrHelper->SetUeAntennaAttribute("NumRows", UintegerValue(ueRows));
    nrHelper->SetUeAntennaAttribute("NumColumns", UintegerValue(ueCols));
    nrHelper->SetGnbAntennaAttribute("NumRows", UintegerValue(gnbRows));
    nrHelper->SetGnbAntennaAttribute("NumColumns", UintegerValue(gnbCols));
    nrHelper->SetGnbPhyAttribute("Numerology", UintegerValue(numerology)); // patch_p1.py (default 0)
    { // patch_busy.py: downlink-capable slots per ms = DL, F and S slots of the TDD pattern (empty = all flexible)
        uint32_t nTok = 0, nDl = 0;
        std::stringstream ps(tddPattern);
        std::string tok;
        while (std::getline(ps, tok, '|'))
        {
            if (tok.empty())
            {
                continue;
            }
            ++nTok;
            nDl += (tok == "DL" || tok == "F" || tok == "S") ? 1 : 0;
        }
        g_dlSlotsPerMs = double(1u << numerology) * (nTok > 0 ? double(nDl) / nTok : 1.0);
        std::cout << "busy-slot share: " << g_dlSlotsPerMs << " downlink-capable slots per ms (patch_busy.py)" << std::endl;
    }
    if (!tddPattern.empty())
    {
        nrHelper->SetGnbPhyAttribute("Pattern", StringValue(tddPattern)); // [NR-API] patch_tdd.py
        std::cout << "TDD pattern " << tddPattern << std::endl;
    }
    nrHelper->SetGnbPhyAttribute("TxPower", DoubleValue(txRsu));

#if OODA_ENABLE_HANDOVER
    if (handover)
    {
        nrHelper->SetHandoverAlgorithmType("ns3::NrA3RsrpHandoverAlgorithm");              // [NR-API]
        nrHelper->SetHandoverAlgorithmAttribute("Hysteresis", DoubleValue(hysteresisDb));   // [NR-API]
        nrHelper->SetHandoverAlgorithmAttribute("TimeToTrigger", TimeValue(MilliSeconds(tttMs))); // [NR-API]
    }
#endif

    if (prioSched)
    {
        nrHelper->SetSchedulerTypeId(NrMacSchedulerTdmaQos::GetTypeId()); // [NR-API]
        nrHelper->SetGnbBwpManagerAlgorithmAttribute("GBR_V2X", UintegerValue(0)); // [NR-API]
        nrHelper->SetUeBwpManagerAlgorithmAttribute("GBR_V2X", UintegerValue(0)); // [NR-API]
        g_prioOn = true;
    }
    if (prbSplit)
    {
        nrHelper->SetSchedulerTypeId(OodaSplitScheduler::GetTypeId());                                    // TdmaQos + class split
        Config::SetDefault("ns3::NrMacSchedulerNs3::SchedLcAlgorithmType", TypeIdValue(OodaSplitLc::GetTypeId())); // [NR-API]
        nrHelper->SetGnbBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_PREMIUM", UintegerValue(0)); // [NR-API]
        nrHelper->SetUeBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_PREMIUM", UintegerValue(0));  // [NR-API]
    }
    if (g_ofdma) // patch_ofdma.py
    {
        if (!prioSched)
        {
            NS_FATAL_ERROR("--ofdma=1 needs --prioSched=1 (QoS scheduler)");
        }
        if (g_ufAll || g_qRule || g_b2UrllcFirst || g_b2HarqOldest)
        {
            NS_FATAL_ERROR("--urllcFirst/--harqOldest/--ufAll/--qRule are TDMA-only: not with --ofdma=1");
        }
        nrHelper->SetSchedulerTypeId(OodaOfdmaScheduler::GetTypeId()); // [NR-API]
        Config::SetDefault("ns3::NrMacSchedulerNs3::SchedLcAlgorithmType", TypeIdValue(NrMacSchedulerLcRR::GetTypeId())); // [NR-API]
        std::cout << "scheduler: OFDMA QoS (OodaOfdmaScheduler)" << std::endl;
    }
    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());
    if (ueTxPower >= 0.0)
    {
        nrHelper->SetUePhyAttribute("TxPower", DoubleValue(ueTxPower)); // [NR-API]
    }
    NetDeviceContainer ueDevs = nrHelper->InstallUeDevice(ueNodes, band.GetBwps());

    /* per-site TX power (site 0 = macro) and cellId -> site map */
    for (uint32_t k = 0; k < N_SITES; ++k)
    {
        Ptr<NrGnbNetDevice> g = DynamicCast<NrGnbNetDevice>(gnbDevs.Get(k));
        nrHelper->GetGnbPhy(gnbDevs.Get(k), 0)->SetAttribute("TxPower", DoubleValue(k == 0 ? txMacro : txRsu)); // [NR-API]
        g_ctx.cellToSite[g->GetCellId()] = k;
        g_fastCellSite[g->GetCellId()] = k;
    }
    g_gnbPhy.clear();
    for (uint32_t k = 0; k < N_SITES; ++k)
    {
        g_gnbPhy.push_back(nrHelper->GetGnbPhy(gnbDevs.Get(k), 0)); // [NR-API]
    }
    g_curTx.clear();
    for (uint32_t k = 0; k < N_SITES; ++k)
    {
        g_curTx.push_back(k == 0 ? txMacro : txRsu);
    }
    if (g_fastMode > 0)
    {
        g_baseTx = g_curTx;
        g_fastOff.assign(g_curTx.size(), 0.0);
        g_fastLast.assign(g_curTx.size(), -1e9);
        g_gain.assign(nUe, {});
        g_gainT.assign(nUe, {});
        for (uint32_t i = 0; i < nUe; ++i)
        {
            g_gain[i].fill(-200.0);
            g_gainT[i].fill(-1e9);
        }
        g_ueRate.assign(nUe, double(packetRate));
        g_embbPps = multiClass ? embbRate / (embbPkt * 8.0) : 0.0;
        if (g_fastMode == 2)
        {
            if (fastModel.empty())
            {
                NS_FATAL_ERROR("--fastMode=2 needs --fastModel=fast_model.csv");
            }
            LoadFastModel(fastModel);
        }
        g_fastLog.open(outPrefix + "_fast.csv");
        g_fastLog << std::fixed << std::setprecision(4) << "t,n_vehicles,cost_before,cost_after,changes";
        for (uint32_t s = 0; s < g_baseTx.size() && s < 12; ++s)
        {
            g_fastLog << ",off_" << s;
        }
        g_fastLog << "\n";
        Simulator::Schedule(Seconds(1.0), &FastTick, MilliSeconds(g_fastTickMs));
        std::cout << "fast layer v2 ON: mode " << g_fastMode << ", settle " << g_fastSettleMs << " ms, eMBB guard " << g_fastEmbbGuard << ", tick " << g_fastTickMs << " ms, hold " << g_fastHoldMs << " ms, margin "
                  << g_fastMargin << ", min offset " << g_fastMinOff << " dB" << (g_fastMode == 2 ? ", model " + fastModel : std::string()) << "\n";
    }
    if (!ctrlDir.empty())
    {
        g_ctrlDir = ctrlDir;
        g_ctrlTimeout = ctrlTimeout;
        std::cout << "closed-loop control ON via " << ctrlDir << "\n";
    }
    if (!powerSchedule.empty())
    {
        const int nch = LoadPowerSchedule(powerSchedule, tStart);
        if (nch < 0)
        {
            return 1;
        }
        std::cout << "power schedule ON: " << nch << " changes from " << powerSchedule << "\n";
    }
    int64_t stream = 1;
    stream += nrHelper->AssignStreams(gnbDevs, stream);
    stream += nrHelper->AssignStreams(ueDevs, stream);

    Ipv4InterfaceContainer ueIf = epcHelper->AssignUeIpv4Address(NetDeviceContainer(ueDevs));
    for (uint32_t i = 0; i < nUe; ++i)
    {
        Ptr<Ipv4StaticRouting> r = rh.GetStaticRouting(ueNodes.Get(i)->GetObject<Ipv4>());
        r->SetDefaultRoute(epcHelper->GetUeDefaultGatewayAddress(), 1);
    }

#if OODA_ENABLE_HANDOVER
    if (handover)
    {
        for (uint32_t a = 0; a < N_SITES; ++a)
        {
            for (uint32_t b = a + 1; b < N_SITES; ++b)
            {
                epcHelper->AddX2Interface(gnbNodes.Get(a), gnbNodes.Get(b)); // [NR-API]
            }
        }
    }
#endif

    nrHelper->AttachToClosestGnb(ueDevs, gnbDevs);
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
            NrQosFlow flow(NrQosFlow::GBR_V2X, q);
            nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), flow, rule); // [NR-API]
            if (prbSplit)
            {
                Ptr<NrQosRule> er = Create<NrQosRule>();
                NrQosRule::PacketFilter ef;
                ef.direction = NrQosRule::DOWNLINK;
                ef.localPortStart = static_cast<uint16_t>(10000 + i); // the vehicle's eMBB downlink port
                ef.localPortEnd = static_cast<uint16_t>(10000 + i);
                er->Add(ef);
                NrQosFlow eflow(NrQosFlow::NGBR_VIDEO_TCP_PREMIUM);
                nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), eflow, er); // [NR-API]
            }
        }
        if (prbSplit)
        {
            std::cout << "class split ON: eMBB downlink -> 5QI 8 flow per vehicle; OodaSplitScheduler, shares from prb_KKKK.csv\n";
        }
        std::cout << "priority flow ON: TdmaQos scheduler; ToS 0xb8 -> 5QI 75 (GBR_V2X) dedicated flow per vehicle\n";
    }

    g_ueWin.assign(nUe, UeWin());
    g_laRsrp.assign(nUe, {});
    g_laT.assign(nUe, LA_T_DEFAULT);
    g_laWin.assign(nUe, LaWin());
    g_dg.assign(nUe, {});
    g_dgUrgent.assign(nUe, 0);
    g_dgSinr.assign(nUe, 0.0);
    g_dgEmbbN.assign(nUe, 0);
    g_nbr.assign(nUe, {});
#if OODA_ENABLE_RADIO_TRACES
    for (uint32_t i = 0; radioTraces && i < nUe; ++i)
    {
        Ptr<NrUeNetDevice> d = DynamicCast<NrUeNetDevice>(ueDevs.Get(i));
        d->GetPhy(0)->TraceConnectWithoutContext("DlCtrlSinr", MakeBoundCallback(&OnSinr, i));
        d->GetPhy(0)->TraceConnectWithoutContext("ReportUeMeasurements", MakeBoundCallback(&OnUeMeas, i)); // [NR-API]
        d->GetRrc()->TraceConnectWithoutContext("HandoverEndOk",
                                                 MakeBoundCallback(&OnHandoverEnd, i)); // [NR-API]
    }
#endif

    if (g_diag)
    {
        if (!prioSched || !g_mc)
        {
            NS_FATAL_ERROR("--diag=1 needs --prioSched=1 and --multiClass=1");
        }
        g_dgDropLog.open(outPrefix + "_diag_drop.csv");
        g_dgDropLog << std::fixed << std::setprecision(4) << "t,t_abs,vehicle_id,class,dir,seq,reason,bytes\n";
        g_dgHarqLog.open(outPrefix + "_diag_harq.csv");
        g_dgHarqLog << std::fixed << std::setprecision(4) << "t,t_abs,site,vehicle_id,dir,tb_bytes,kind\n";
        g_dgHoLog.open(outPrefix + "_diag_ho.csv");
        g_dgHoLog << std::fixed << std::setprecision(4) << "t,t_abs,vehicle_id,event,site,target_site\n";
        NrRlc::s_diagDrop = &DiagRlcDrop;
        NrMacSchedulerNs3::s_diagHarq = &DiagHarq;
        for (uint32_t i = 0; i < nUe; ++i)
        {
            Ptr<NrUeRrc> rrc = DynamicCast<NrUeNetDevice>(ueDevs.Get(i))->GetRrc();
            rrc->TraceConnectWithoutContext("HandoverStart", MakeBoundCallback(&DiagHoStart, i));
            rrc->TraceConnectWithoutContext("HandoverEndOk", MakeBoundCallback(&DiagHoEnd, i, std::string("end_ok")));
            rrc->TraceConnectWithoutContext("HandoverEndError", MakeBoundCallback(&DiagHoEnd, i, std::string("end_error")));
        }
    }

    if (g_cioExplore > 0) // patch_obs.py
    {
        if (ctrlDir.empty() || !g_ctrlNoWait || g_cioCtrl || !g_cioFixed.empty())
        {
            NS_FATAL_ERROR("--cioExplore needs --ctrlDir and --ctrlNoWait=1, and no --cioCtrl/--cioFixed");
        }
        g_expRng.seed(g_cioExplore);
        {
            std::stringstream es(g_expSitesStr);
            std::string t;
            while (std::getline(es, t, ','))
            {
                if (!t.empty())
                {
                    g_expSites.insert((uint32_t)std::stoul(t));
                }
            }
        }
        if (g_expHoldMin < 1 || g_expHoldMax < g_expHoldMin)
        {
            NS_FATAL_ERROR("--expHoldMin/--expHoldMax: need 1 <= min <= max");
        }
        std::cout << "exploration round 2 settings: sites " << (g_expSitesStr.empty() ? std::string("all busy") : g_expSitesStr) << ", hold "
                  << g_expHoldMin << "-" << g_expHoldMax << " windows" << std::endl;
        g_cioLog.open(outPrefix + "_cio_5s.csv");
        g_cioLog << std::fixed << std::setprecision(3) << "k,t_end,site,cio_db\n";
        std::cout << "CIO: exploration, seed " << g_cioExplore << " (busy sites >= " << EXPLORE_MIN_VEH << " vehicles; 0/-3/-6/-9 dB, hold 2-6 windows)" << std::endl;
    }
    if ((g_obsAll || g_ctrlNoWait) && ctrlDir.empty())
    {
        NS_FATAL_ERROR("--obsAll/--ctrlNoWait need --ctrlDir");
    }
    if (g_cioCtrl && !g_cioFixed.empty())
    {
        NS_FATAL_ERROR("--cioCtrl and --cioFixed are separate arms");
    }
    if (g_cioCtrl || !g_cioFixed.empty())
    {
        if (g_cioCtrl && ctrlDir.empty())
        {
            NS_FATAL_ERROR("--cioCtrl=1 needs --ctrlDir");
        }
        std::stringstream fs(g_cioFixed);
        std::string tok;
        while (std::getline(fs, tok, ','))
        {
            const auto c = tok.find(':');
            if (c == std::string::npos)
            {
                NS_FATAL_ERROR("--cioFixed wants site:dB pairs, got " << tok);
            }
            g_cio[(uint32_t)std::stoul(tok.substr(0, c))] = std::stod(tok.substr(c + 1));
        }
        g_cioLog.open(outPrefix + "_cio_5s.csv");
        g_cioLog << std::fixed << std::setprecision(3) << "k,t_end,site,cio_db\n";
        std::cout << "CIO: " << (g_cioCtrl ? "from the loop (cio_KKKK.csv)" : "fixed " + g_cioFixed) << std::endl;
    }
    if ((g_ufAll || g_qRule) && !g_olla)
    {
        NS_FATAL_ERROR("--ufAll/--qRule need --olla=1");
    }
    if (g_ufAll && g_qRule)
    {
        NS_FATAL_ERROR("--ufAll and --qRule are separate arms");
    }
    if (g_olla)
    {
        g_qrLog.open(outPrefix + "_rule_5s.csv");
        g_qrLog << std::fixed << std::setprecision(4)
                << "site,window_start,window_end,urllc_first_share,switches,embb_q_bytes,urllc_hol_ms_mean,urllc_hol_ms_max\n";
        std::cout << "R0: ufAll " << g_ufAll << ", qRule " << g_qRule << " (eMBB queue > " << QR_EMBB_Q << " B or URLLC HOL > "
                  << QR_HOL_MS << " ms, hold " << QR_HOLD_S << " s)" << std::endl;
    }
    if (g_ulDiag || g_ulOlla)
    {
        if (!radioTraces)
        {
            NS_FATAL_ERROR("--ulDiag/--ulOlla need --radioTraces=1 (measurement reports)");
        }
        g_ulWin.assign(nUe, UlWin());
        NrMacSchedulerNs3::s_ulOllaLog = &UlOllaLog;
        Simulator::Schedule(Seconds(0.05), &UlDiagTick);
    }
    if (g_ulDiag)
    {
        g_ulTbLog.open(outPrefix + "_ul_tb.csv");
        g_ulTbLog << std::fixed << std::setprecision(4)
                  << "t,t_abs,site,vehicle_id,class,tb_bytes,mcs,rv,sinr_db,sinr_min_db,tbler,corrupt,n_rb,n_sym\n";
        g_ulVehLog.open(outPrefix + "_ul_veh_5s.csv");
        g_ulVehLog << std::fixed << std::setprecision(4)
                   << "vehicle_id,class,window_start,window_end,serving_site,rsrp_serv_dbm,rsrp_best_nbr_dbm,ul_tb,ul_first,"
                      "ul_first_fail,bler_first,mean_mcs_first,mean_sinr_first_db,min_sinr_first_db,mean_ul_olla_offset\n";
        for (uint32_t k = 0; k < g_gnbPhy.size(); ++k)
        {
            g_gnbPhy[k]->GetSpectrumPhy()->TraceConnectWithoutContext("RxPacketTraceGnb", MakeCallback(&UlTbTrace)); // [NR-API]
        }
        Simulator::Schedule(Seconds(WINDOW_SIZE), &UlVehDump, 0.0);
    }
    std::cout << "uplink: diagnostics " << (g_ulDiag ? "ON" : "off") << ", UL OLLA " << (g_ulOlla ? "ON (target 0.1)" : "off") << "\n";
    if (g_olla)
    {
        if (!radioTraces)
        {
            NS_FATAL_ERROR("--olla=1 needs --radioTraces=1 (measurement reports)");
        }
        g_laLog.open(outPrefix + "_la_5s.csv");
        g_b2Log.open(outPrefix + "_load_5s.csv");
        g_b2Log << std::fixed << std::setprecision(4) << "site,window_start,window_end,vehicles,busy_share,demand_slot_share,sym_util,urllc_queue_bytes,embb_queue_bytes,urllc_first_share\n";
        std::cout << "B2: urllcFirst " << g_b2UrllcFirst << ", harqOldest " << g_b2HarqOldest << ", busy target " << g_b2BusyT << ", rlcBuf " << g_b2RlcBuf << std::endl;
        g_laLog << std::fixed << std::setprecision(4) << "vehicle_id,window_start,window_end,first_tx,first_nack,bler,mean_offset,mean_target,protected_share\n";
        NrMacSchedulerNs3::s_ollaTarget = &LaTarget;
        NrMacSchedulerNs3::s_ollaLog = &LaLog;
        Simulator::Schedule(Seconds(0.05), &LaTick);
        Simulator::Schedule(Seconds(WINDOW_SIZE), &LaDump, 0.0);
        std::cout << "link adaptation: OLLA ON (target " << LA_T_DEFAULT << ")" << (g_laCtrl ? ", controller ON (protected target 0.01: 5QI-75 flow or neighbour within 3 dB)" : ", controller off") << "\n";
    }

    if (g_profile == 1)
    {
        if (!prioSched || !g_mc)
        {
            NS_FATAL_ERROR("--profile=1 needs --prioSched=1 and --multiClass=1");
        }
        g_vclass.assign(nUe, 0);
        uint32_t nc[3] = {0, 0, 0};
        for (uint32_t i = 0; i < nUe; ++i)
        {
            g_vclass[i] = g_emIds.count(ids[i]) ? 0 : static_cast<int>(Fnv1a(ids[i]) % 3);
            nc[g_vclass[i]]++;
        }
        std::cout << "profile P1: one class per vehicle: URLLC " << nc[0] << ", eMBB " << nc[1] << ", mMTC " << nc[2]
                  << " (numerology " << numerology << ", bandwidth " << bw / 1e6 << " MHz, carrier " << freq / 1e9 << " GHz)" << std::endl;
    }
    /* traffic: UDP downlink, only while the vehicle exists in SUMO */
    const double interval = 1.0 / packetRate;
    g_snd.assign(nUe, Ptr<OodaSender>());
    for (uint32_t i = 0; i < nUe; ++i)
    {
        const Traj& tr = g_traj.at(ids[i]);
        const uint16_t port = 9000 + i;
        UdpServerHelper server(port);
        ApplicationContainer sa = server.Install(ueNodes.Get(i));
        sa.Start(Seconds(0.5));
        sa.Stop(Seconds(simEnd));
        if (g_diag)
        {
            sa.Get(0)->TraceConnectWithoutContext("Rx", MakeBoundCallback(&DiagRx, i, 0));
        }
        UdpClientHelper client(ueIf.GetAddress(i), port);
        client.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));
        client.SetAttribute("Interval", TimeValue(Seconds(interval)));
        client.SetAttribute("PacketSize", UintegerValue(packetSize));
        const double caStart = std::max(1.0, tr.front().t) + i * 0.001;
        if (tr.back().t > caStart) // else the vehicle left before its traffic could start: no sender (was: Stop<Start => ghost)
        {
            if (prioSched)
            {
                Ptr<OodaSender> snd = CreateObject<OodaSender>();
                const bool p1Silent = g_profile == 1 && g_vclass[i] != 0; // P1: only URLLC vehicles send commands (alerts wake others)
                snd->Setup(InetSocketAddress(ueIf.GetAddress(i), port), packetSize, p1Silent ? Seconds(1e6) : Seconds(interval));
                snd->SetAperiodic(g_profile == 1);
                remoteHost->AddApplication(snd);
                snd->SetStartTime(Seconds(caStart));
                snd->SetStopTime(Seconds(tr.back().t));
                g_snd[i] = snd;
                snd->m_dgUe = i;
                if (!g_emIds.empty())
                {
                    CliRef c{};
                    c.tr = &tr;
                    c.isAmb = g_emIds.count(ids[i]) > 0;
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
                if (!g_emIds.empty())
                {
                    g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, g_emIds.count(ids[i]) > 0});
                }
            }
            if (g_mc)
            {
                const double t1 = tr.back().t;
                if (g_profile == 0 || g_vclass[i] == 1)
                { // eMBB downlink (maps / video; P1: eMBB vehicles only)
                    UdpServerHelper es(10000 + i);
                    ApplicationContainer a1 = es.Install(ueNodes.Get(i));
                    a1.Start(Seconds(0.5));
                    a1.Stop(Seconds(simEnd));
                    if (g_diag)
                    {
                        a1.Get(0)->TraceConnectWithoutContext("Rx", MakeBoundCallback(&DiagRx, i, 1));
                    }
                    UdpClientHelper ec(ueIf.GetAddress(i), 10000 + i);
                    ec.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));
                    ec.SetAttribute("Interval", TimeValue(Seconds(embbPkt * 8.0 / embbRate)));
                    ec.SetAttribute("PacketSize", UintegerValue(embbPkt));
                    ApplicationContainer a2 = ec.Install(remoteHost);
                    a2.Start(Seconds(caStart + 0.0003));
                    a2.Stop(Seconds(t1));
                    if (g_diag)
                    {
                        a2.Get(0)->TraceConnectWithoutContext("Tx", MakeBoundCallback(&DiagEmbbTx, i));
                    }
                }
                if (g_profile == 1 && g_vclass[i] == 1) // P1: eMBB uplink cooperative perception
                {
                    UdpServerHelper ps(13000 + i);
                    ApplicationContainer b1 = ps.Install(remoteHost);
                    b1.Start(Seconds(0.5));
                    b1.Stop(Seconds(simEnd));
                    UdpClientHelper pc(inetIf.GetAddress(1), 13000 + i);
                    pc.SetAttribute("MaxPackets", UintegerValue(std::numeric_limits<uint32_t>::max()));
                    pc.SetAttribute("Interval", TimeValue(Seconds(1.0 / percRate)));
                    pc.SetAttribute("PacketSize", UintegerValue(percPkt));
                    ApplicationContainer b2 = pc.Install(ueNodes.Get(i));
                    b2.Start(Seconds(caStart + 0.0012));
                    b2.Stop(Seconds(t1));
                }
                for (int u = 0; u < 2; ++u) // uplink: mMTC sensor reports, URLLC status messages
                {
                    if (g_profile == 1 && g_vclass[i] != (u == 0 ? 2 : 0))
                    {
                        continue; // P1: mMTC reports from mMTC vehicles, status messages from URLLC vehicles
                    }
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

    /* FlowMonitor + outputs */
    FlowMonitorHelper fmh;
    g_ctx.monitor = fmh.InstallAll();
    g_ctx.classifier = DynamicCast<Ipv4FlowClassifier>(fmh.GetClassifier());
    g_ctx.remoteHost = inetIf.GetAddress(1);
    g_ctx.ids = ids;
    g_ctx.ueDevs = ueDevs;
    if (g_mc)
    {
        std::cout << "multi-class traffic ON: eMBB DL " << embbRate / 1e6 << " Mbit/s, mMTC UL " << mmtcRate << " pkt/s x " << mmtcPkt
                  << " B, URLLC UL " << camRate << " pkt/s x " << camPkt << " B per vehicle\n";
    }
    if (g_uePowOn)
    {
        Ptr<NrUePhy> ph0 = DynamicCast<NrUeNetDevice>(ueDevs.Get(0))->GetPhy(0);
        g_ueDefault = ph0->GetTxPower(); // [NR-API]
        g_ueCur.assign(nUe, g_ueDefault);
        std::cout << "vehicle power control ON: default vehicle TxPower " << g_ueDefault << " dBm\n";
        Simulator::Schedule(Seconds(1.0), &ApplyUePower, MilliSeconds(100));
    }
    for (uint32_t i = 0; i < nUe; ++i)
    {
        g_ctx.ueIp.push_back(ueIf.GetAddress(i));
    }
    g_ctx.ue.open(outPrefix + "_ns3_5s.csv");
    g_ctx.cell.open(outPrefix + "_cells_5s.csv");
    if (g_nbrOn)
    {
        g_nbrLog.open(outPrefix + "_nbr_5s.csv");
        g_nbrLog << std::fixed << std::setprecision(3) << "vehicle_id,window_start,window_end,site,rsrp_dbm,n_reports,serving,cell_tx_dbm,warmup\n";
    }
    if (g_prbOn)
    {
        g_prbLog.open(outPrefix + "_prb_5s.csv");
        g_prbLog << std::fixed << std::setprecision(4)
                 << "window_start,window_end,site,no_split,urllc_pct,embb_pct,mmtc_pct,first,dl_bytes_urllc,dl_bytes_embb,embb_byte_frac\n";
    }
    if (g_mc)
    {
        g_cls.open(outPrefix + "_class_5s.csv");
        g_cls << std::fixed << std::setprecision(6)
              << "vehicle_id,window_start,window_end,class,dir,tx_packets,rx_packets,lost_packets,packet_loss_percent,mean_delay_ms,"
                 "throughput_mbps,serving_cell,warmup,mean_jitter_ms\n"; // patch_jitter.py
    }
    g_ctx.ue << std::fixed << std::setprecision(6)
             << "vehicle_id,ue_index,window_start,window_end,tx_packets,rx_packets,lost_packets,"
                "packet_loss_percent,throughput_mbps,mean_delay_ms,mean_jitter_ms,tx_bytes,rx_bytes,"
                "serving_cell,handovers,rsrp_dbm,sinr_db,x,y,speed_mps,accel_mps2,warmup\n";
    g_ctx.cell << std::fixed << std::setprecision(6)
               << "cell,window_start,window_end,attached_active_ues,tx_packets,rx_packets,"
                  "packet_loss_percent,dl_throughput_mbps,warmup\n";

    for (double ws = 0.0; ws < simEnd - 1e-9; ws += WINDOW_SIZE)
    {
        const double we = std::min(ws + WINDOW_SIZE, simEnd);
        Simulator::Schedule(Seconds(we), &DumpWindow, ws, we);
    }

    for (const auto& eid : g_emIds)
    {
        if (g_traj.count(eid))
        {
            g_ambs.push_back(&g_traj.at(eid));
        }
    }
    if (!g_ambs.empty())
    {
        g_amb = g_ambs.front();
        g_alertR = alertRadius;
        g_baseRate = packetRate;
        g_alertRate = alertRate;
        g_ambRate = ambRate;
        g_ambEnd = simEnd;
        Simulator::Schedule(Seconds(1.0), &UpdateRates, MilliSeconds(100));
        std::cout << "emergency alert rule ON for " << g_ambs.size() << " emergency vehicle(s) (radius " << alertRadius << " m, " << alertRate << "/" << ambRate << " pkt/s)\n";
    }
    Simulator::Stop(Seconds(simEnd));
    g_obsCap.assign(g_ctx.ids.size(), ObsCap()); // patch_obs.py
    if (!g_cio.empty())
    {
        Simulator::Schedule(Seconds(0.0), &CioApply); // patch_cio.py: fixed check arm
    }
    Simulator::Run();
    std::cout << "gNB downlink packets dropped, vehicle context gone: " << NrGnbRrc::s_noUeDrops << std::endl; // patch_nouedrop_sc.py
    NrMacSchedulerNs3::s_ulOllaLog = nullptr; // patch_uldiag.py
    if (g_qrLog.is_open())
    {
        g_qrLog.close();
    }
    if (g_ulDiag)
    {
        g_ulDiag = false;
        g_ulTbLog.close();
        g_ulVehLog.close();
    }
    if (g_olla)
    {
        NrMacSchedulerNs3::s_ollaTarget = nullptr;
        NrMacSchedulerNs3::s_ollaLog = nullptr;
        g_laLog.close();
        g_b2Log.close();
    }
    if (g_diag)
    {
        NrRlc::s_diagDrop = nullptr; // entities disposed from here on are the end of the run, not losses
        NrMacSchedulerNs3::s_diagHarq = nullptr;
        g_dgDropLog.close();
        g_dgHarqLog.close();
        g_dgHoLog.close();
        DiagWrite(outPrefix);
    }
    g_ctx.ue.close();
    g_ctx.cell.close();
    if (g_fastMode > 0)
    {
        g_fastLog.close();
        std::cout << "fast layer: " << g_fastChanges << " power changes\n";
    }
    if (g_prbOn)
    {
        g_prbLog.close();
    }
    if (g_mc)
    {
        g_cls.close();
    }
    Simulator::Destroy();
    if (!powerSchedule.empty())
    {
        std::cout << "power changes applied: " << g_powApplied << "\n";
    }
    if (!g_ctrlDir.empty())
    {
        std::ofstream ef(CtrlPath("end.flag"));
        ef << "done\n";
    }
    std::cout << "Wrote " << outPrefix << "_ns3_5s.csv and " << outPrefix << "_cells_5s.csv\n";
    return 0;
}
