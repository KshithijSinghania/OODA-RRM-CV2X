#!/usr/bin/env python3
"""Add the S4 'ambulance alert' traffic rule to indore-nr-12cell.cc (apply AFTER patch_ghost.py). Default behaviour is unchanged:
nothing happens unless you pass --ambulanceId=AMBULANCE_01.
Rule reconstructed from the S4 data (tx_packets per 5 s = 500 + 250 x fraction of the window inside the alert zone; ambulance 1000; 540 B packets):
  every 0.1 s: ambulance sends at --ambRate (200 Hz); every other vehicle within --alertRadius (300 m) of the ambulance sends at
  --alertRate (150 Hz); everyone else at --packetRate (100 Hz).  Rates are changed by updating the UdpClient 'Interval' at run time.
usage: python3 patch_ambulance.py scratch/indore-nr-12cell.cc      (writes a .bak2 copy first)"""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
def rep(old, new):
    global s
    if s.count(old) != 1: sys.exit(f"anchor not found exactly once:\n{old[:90]}\n(did you apply patch_ghost.py first? otherwise send me the file)")
    s = s.replace(old, new)

# 1. globals + update function, placed before the radio-logging section
rep("/* ------------------------------------------------------------- radio logging */",
"""/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */
struct CliRef
{
    Ptr<UdpClient> app;
    const Traj* tr;
    bool isAmb;
};
static std::vector<CliRef> g_clis;
static const Traj* g_amb = nullptr;
static double g_alertR = 300.0, g_baseRate = 100.0, g_alertRate = 150.0, g_ambRate = 200.0, g_ambEnd = 0.0;

static void
UpdateRates(Time period)
{
    const double now = Simulator::Now().GetSeconds();
    const bool ambOn = g_amb && now >= g_amb->front().t && now < g_amb->back().t;
    Vector ap(0, 0, 0);
    if (ambOn)
    {
        ap = PosAt(*g_amb, now);
    }
    for (const auto& c : g_clis)
    {
        double rate = g_baseRate;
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
        c.app->SetAttribute("Interval", TimeValue(Seconds(1.0 / rate)));
    }
    if (now < g_ambEnd)
    {
        Simulator::Schedule(period, &UpdateRates, period);
    }
}

/* ------------------------------------------------------------- radio logging */""")

# 2. options
rep("    double tStart = 0.0, tEnd = 0.0, warmup = 0.0;\n",
    "    double tStart = 0.0, tEnd = 0.0, warmup = 0.0;\n    std::string ambId; // empty = no ambulance behaviour (S1-S3, S5, S6 unchanged)\n    double alertRadius = 300.0, alertRate = 150.0, ambRate = 200.0;\n")
rep('    cmd.AddValue("tStart",',
    '    cmd.AddValue("ambulanceId", "vehicle_id of the ambulance; enables the S4 alert-traffic rule", ambId);\n'
    '    cmd.AddValue("alertRadius", "m: vehicles this close to the ambulance send at alertRate", alertRadius);\n'
    '    cmd.AddValue("alertRate", "packets/s inside the alert zone", alertRate);\n'
    '    cmd.AddValue("ambRate", "packets/s sent by the ambulance itself", ambRate);\n'
    '    cmd.AddValue("tStart",')

# 3. register each client that gets created (the ghost-fix block)
rep("""            ApplicationContainer ca = client.Install(remoteHost);
            ca.Start(Seconds(caStart));
            ca.Stop(Seconds(tr.back().t));
""", """            ApplicationContainer ca = client.Install(remoteHost);
            ca.Start(Seconds(caStart));
            ca.Stop(Seconds(tr.back().t));
            if (!ambId.empty())
            {
                g_clis.push_back({DynamicCast<UdpClient>(ca.Get(0)), &tr, ids[i] == ambId});
            }
""")

# 4. start the rate updater before the simulation runs
rep("    Simulator::Stop(Seconds(simEnd));\n    Simulator::Run();",
"""    if (!ambId.empty() && g_traj.count(ambId))
    {
        g_amb = &g_traj.at(ambId);
        g_alertR = alertRadius;
        g_baseRate = packetRate;
        g_alertRate = alertRate;
        g_ambRate = ambRate;
        g_ambEnd = simEnd;
        Simulator::Schedule(Seconds(1.0), &UpdateRates, MilliSeconds(100));
        std::cout << "ambulance alert rule ON for " << ambId << " (radius " << alertRadius << " m, " << alertRate << "/" << ambRate << " pkt/s)\\n";
    }
    Simulator::Stop(Seconds(simEnd));
    Simulator::Run();""")
shutil.copy(p, p + ".bak2"); open(p, "w").write(s); print("patched", p, "(backup:", p + ".bak2)")
