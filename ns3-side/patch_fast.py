#!/usr/bin/env python3
"""Per-tick fast layer inside ns-3 (master plan steps 1-2; fixes L8: the enforcer slot now acts every tick on live state).
Apply AFTER patch_nbr.py.  usage:  python3 patch_fast.py scratch/indore-nr-12cell.cc   then ./ns3 build

--fastMode=0  off (default): the scenario is exactly as before.
--fastMode=1  slot only: every tick the fast layer collects its live inputs and logs them, but changes nothing
              (check: results must equal the same run without the fast layer).
--fastMode=2  calibrated model controller in the slot: every --fastTickMs (default 100 ms)
                inputs  : for every vehicle on the road, its latest path gain to every cell (RSRP report - that cell's power
                          at report time; reports arrive about every 200 ms), its serving cell, its URLLC rate and eMBB rate
                model   : SINR = RSRP_serving / (alpha * sum RSRP_others + noise); serving cell after an A3 check (hysteresis);
                          loss per class from the measured SINR curves, with the HANDOVER curve whenever the predicted serving
                          cell differs from the current one (each predicted handover is charged its measured cost)
                decision: per-cell power cut from 0/-3/-6/-9/-12 dB (not below --fastMinOff), coordinate search over cells,
                          a change is taken only if it lowers the predicted weighted loss by more than --fastMargin (1 %),
                          and a cell's power changes at most once per --fastHoldMs (1000 ms)
                weights : per cell, URLLC and eMBB weights from the controller's fast_KKKK.csv ('site,w_urllc,w_embb', the cell's
                          Orient qos_weights); 1/1 without a controller
              Model parameters come from --fastModel (fast_model.csv, fitted on calibration seeds 4-6 only).
              In fast mode the controller's resp power is not applied (the fast layer owns cell power); priority, split, etc. as before.
<outPrefix>_fast.csv: per tick t, vehicles used, predicted cost before/after, changes, the 12 cell offsets."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_fastMode' in s: sys.exit('already patched')
if 'g_nbrOn' not in s: sys.exit('apply patch_nbr.py first')

GLOB = r'''/* ---------------------------------------------------------------- per-tick fast layer (patch_fast.py) */
static int g_fastMode = 0;                                   // --fastMode: 0 off, 1 slot only, 2 calibrated model controller
static double g_fastTickMs = 100.0, g_fastHoldMs = 1000.0, g_fastMargin = 0.01, g_fastMinOff = -12.0;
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

'''

FUNCS = r'''static void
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
FastCost(const std::vector<FastUe>& U, const std::vector<double>& off, uint32_t nS)
{
    double c = 0.0;
    double R[12], lin[12];
    for (const auto& u : U)
    {
        double best = -1e9;
        uint32_t bj = u.s0;
        double tot = 0.0;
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
        const double sinr = 10.0 * std::log10(lin[sv] / (g_fmAlpha * (tot - lin[sv]) + g_fmNoiseMw));
        const bool ho = sv != u.s0;
        const auto wi = g_fastW.find(sv);
        const double wu = wi == g_fastW.end() ? 1.0 : wi->second.first;
        const double we = wi == g_fastW.end() ? 1.0 : wi->second.second;
        c += wu * u.ru * FmLoss(ho ? "urllc-dl:1" : "urllc-dl:0", sinr) + we * u.re * FmLoss(ho ? "embb-dl:1" : "embb-dl:0", sinr);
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
    const double c0 = U.empty() ? 0.0 : FastCost(U, off, nS);
    double c1 = c0;
    uint32_t nch = 0;
    if (g_fastMode == 2 && !U.empty())
    {
        static const double LEV[5] = {0.0, -3.0, -6.0, -9.0, -12.0};
        for (int sweep = 0; sweep < 2; ++sweep)
        {
            for (uint32_t s = 0; s < nS; ++s)
            {
                if (now - g_fastLast[s] < g_fastHoldMs / 1000.0)
                {
                    continue; // hold time: at most one change per cell per hold period
                }
                double bestL = off[s], bestC = c1;
                for (double L : LEV)
                {
                    if (L < g_fastMinOff - 1e-9 || std::fabs(L - off[s]) < 1e-9)
                    {
                        continue;
                    }
                    const double keep = off[s];
                    off[s] = L;
                    const double c = FastCost(U, off, nS);
                    off[s] = keep;
                    if (c < bestC * (1.0 - g_fastMargin))
                    {
                        bestC = c;
                        bestL = L;
                    }
                }
                if (std::fabs(bestL - off[s]) > 1e-9)
                {
                    off[s] = bestL;
                    c1 = bestC;
                }
            }
        }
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
{'''

READW = r'''            if (g_fastMode > 0)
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
                char rb[64];'''

SETUP = r'''        g_curTx.push_back(k == 0 ? txMacro : txRsu);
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
        std::cout << "fast layer ON: mode " << g_fastMode << ", tick " << g_fastTickMs << " ms, hold " << g_fastHoldMs << " ms, margin "
                  << g_fastMargin << ", min offset " << g_fastMinOff << " dB" << (g_fastMode == 2 ? ", model " + fastModel : std::string()) << "\n";
    }
'''

reps = [
    ('/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n',
     GLOB + '/* ---------------------------------------------------------------- ambulance alert traffic (reconstructed from S4 data) */\n'),
    ('        g_ctx.cellToSite[g->GetCellId()] = k;\n',
     '        g_ctx.cellToSite[g->GetCellId()] = k;\n        g_fastCellSite[g->GetCellId()] = k;\n'),
    ('    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())\n',
     '''    if (g_fastMode > 0 && std::isfinite(rsrp) && idx < g_gain.size())
    {
        const auto st = g_fastCellSite.find(cellId);
        if (st != g_fastCellSite.end() && st->second < 12 && st->second < g_curTx.size())
        {
            g_gain[idx][st->second] = rsrp - g_curTx[st->second]; // path gain = RSRP - that cell's power now
            g_gainT[idx][st->second] = Simulator::Now().GetSeconds();
        }
    }
    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())
'''),
    ('            c.snd->SetInterval(Seconds(1.0 / rate));\n',
     '            c.snd->SetInterval(Seconds(1.0 / rate));\n            if (c.ue < g_ueRate.size())\n            {\n                g_ueRate[c.ue] = rate;\n            }\n'),
    ('                if (st < g_curTx.size() && std::fabs(v - g_curTx[st]) > 1e-9)\n',
     '                if (g_fastMode == 0 && st < g_curTx.size() && std::fabs(v - g_curTx[st]) > 1e-9) // fast layer owns power\n'),
    ('static void\nApplyUePower(Time period)\n{', FUNCS),
    ('            if (g_prbOn)\n            {\n                char rb[64];', READW),
    ('        g_curTx.push_back(k == 0 ? txMacro : txRsu);\n    }\n', SETUP),
    ('    std::string emergencyIds; // comma-separated emergency vehicles (patch_emerg.py)\n',
     '    std::string emergencyIds; // comma-separated emergency vehicles (patch_emerg.py)\n    std::string fastModel;    // --fastModel (patch_fast.py)\n'),
    ('    cmd.AddValue("nbrLog",',
     '    cmd.AddValue("fastMode", "per-tick fast layer: 0 off, 1 slot only (log), 2 calibrated model controller", g_fastMode);\n'
     '    cmd.AddValue("fastTickMs", "fast layer tick (ms)", g_fastTickMs);\n'
     '    cmd.AddValue("fastHoldMs", "minimum time between power changes of one cell (ms)", g_fastHoldMs);\n'
     '    cmd.AddValue("fastMargin", "relative predicted improvement needed for a change", g_fastMargin);\n'
     '    cmd.AddValue("fastMinOff", "deepest power cut allowed (dB below default)", g_fastMinOff);\n'
     '    cmd.AddValue("fastModel", "calibrated model file (fast_model.csv)", fastModel);\n'
     '    cmd.AddValue("nbrLog",'),
    ('    g_ctx.cell.close();\n',
     '    g_ctx.cell.close();\n    if (g_fastMode > 0)\n    {\n        g_fastLog.close();\n        std::cout << "fast layer: " << g_fastChanges << " power changes\\n";\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_fast'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
