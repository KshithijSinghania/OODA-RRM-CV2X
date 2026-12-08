#!/usr/bin/env python3
"""Add --powerSchedule=file.csv to indore-nr-12cell.cc (apply AFTER patch_ghost.py and patch_ambulance.py).
Default behaviour is unchanged: without the option nothing happens.
CSV (header line skipped): t_start,site,tx_dbm[,anything]   t_start in SUMO time (s), site 0..11, tx_dbm = absolute gNB TxPower.
At each t_start (minus --tStart, clamped to 0) the TxPower of that site is set; it stays until the next entry for that site.
usage: python3 patch_power_schedule.py scratch/indore-nr-12cell.cc      (writes a .bak3 copy first)"""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if "powerSchedule" in s: sys.exit("already patched (powerSchedule present); nothing to do")
def rep(old, new):
    global s
    if s.count(old) != 1: sys.exit(f"anchor not found exactly once:\n{old[:90]}\n(apply patch_ghost.py and patch_ambulance.py first, or send me the file)")
    s = s.replace(old, new)

rep("/* ------------------------------------------------------------- radio logging */",
"""/* ---------------------------------------------------------------- per-window TX power schedule (policy actuation) */
static std::vector<Ptr<NrGnbPhy>> g_gnbPhy;
static uint32_t g_powApplied = 0;

static void
SetSiteTx(uint32_t site, double dbm)
{
    if (site < g_gnbPhy.size())
    {
        g_gnbPhy[site]->SetAttribute("TxPower", DoubleValue(dbm)); // [NR-API] runtime change, read at the next slot
        g_powApplied++;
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

/* ------------------------------------------------------------- radio logging */""")

rep("    double alertRadius = 300.0, alertRate = 150.0, ambRate = 200.0;\n",
    "    double alertRadius = 300.0, alertRate = 150.0, ambRate = 200.0;\n    std::string powerSchedule; // empty = fixed TxPower (default behaviour)\n")
rep('    cmd.AddValue("tStart",',
    '    cmd.AddValue("powerSchedule", "csv t_start,site,tx_dbm: per-site TX power changes at window starts (SUMO time)", powerSchedule);\n    cmd.AddValue("tStart",')
rep("    int64_t stream = 1;\n",
"""    g_gnbPhy.clear();
    for (uint32_t k = 0; k < N_SITES; ++k)
    {
        g_gnbPhy.push_back(nrHelper->GetGnbPhy(gnbDevs.Get(k), 0)); // [NR-API]
    }
    if (!powerSchedule.empty())
    {
        const int nch = LoadPowerSchedule(powerSchedule, tStart);
        if (nch < 0)
        {
            return 1;
        }
        std::cout << "power schedule ON: " << nch << " changes from " << powerSchedule << "\\n";
    }
    int64_t stream = 1;
""")
rep('    std::cout << "Wrote " << outPrefix',
    '    if (!powerSchedule.empty())\n    {\n        std::cout << "power changes applied: " << g_powApplied << "\\n";\n    }\n    std::cout << "Wrote " << outPrefix')
shutil.copy(p, p + ".bak3"); open(p, "w").write(s); print("patched", p, "(backup:", p + ".bak3)")
