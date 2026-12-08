#!/usr/bin/env python3
"""Fast layer version 2 (apply AFTER patch_fast.py incl. its slot-only fix).
usage:  python3 patch_fast2.py scratch/indore-nr-12cell.cc   then ./ns3 build
Changes, each from a general cause found in v1 (fullfast_s1/s2), none tuned on results:
  1 settle    : a vehicle's RSRP report for a cell is ignored for --fastSettleMs (2000 ms) after that cell's power changed
                (reports are filtered over time; right after a change they still reflect the old power, so the path gain
                would be wrong). The previous gain estimate is kept meanwhile (path gain does not depend on power).
  2 default   : default power is the reference. Every tick, each cut cell (outside its hold time) must still beat the SAME
                configuration with that cell at default by --fastMargin, otherwise it goes back to default. New cuts also
                need --fastMargin improvement.
  3 eMBB rule : a power setting whose predicted eMBB loss (rate-weighted, unweighted by class priority) is above the
                prediction for all cells at default power is not allowed (operator service rule, --fastEmbbGuard=1).
  5 load      : the model now includes cell load: utilisation u = sum over a cell's vehicles of DL bit rate /
                (20 MHz * log2(1 + SINR)); loss is multiplied by exp(a + b (u - 0.15)), fitted per class on calibration
                seeds 4-6 (fast_model.csv 'load' lines). Without it, v1 pushed vehicles into busy cells (eMBB +46-49 % there).
  4 hold      : default --fastHoldMs raised to the settle time (2000 ms): a cell is not changed again before the
                reports after its last change can be trusted.
--fastMode=2 behaves as v2 after this patch; v1 is no longer available. Writes .bak_fast2."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_fastSettleMs' in s: sys.exit('already patched')
if 'slot-only mode has no model' not in s: sys.exit('apply patch_fast.py (with its slot-only fix) first')

OLD_DEC = s[s.index('    if (g_fastMode == 2 && !U.empty())\n    {\n        static const double LEV[5]'):]
OLD_DEC = OLD_DEC[:OLD_DEC.index('        for (uint32_t s = 0; s < nS; ++s)\n        {\n            if (std::fabs(off[s] - g_fastOff[s]) > 1e-9)')]
NEW_DEC = r'''    if (g_fastMode == 2 && !U.empty())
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
'''


OLD_FC = s[s.index('static double\nFastCost('):]
OLD_FC = OLD_FC[:OLD_FC.index('static void\nFastTick(')]
NEW_FC = r"""static double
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

"""

reps = [
    ('static double g_fastTickMs = 100.0, g_fastHoldMs = 1000.0, g_fastMargin = 0.01, g_fastMinOff = -12.0;\n',
     'static double g_fastTickMs = 100.0, g_fastHoldMs = 2000.0, g_fastMargin = 0.01, g_fastMinOff = -12.0;\n'
     'static double g_fastSettleMs = 2000.0; // v2: ignore a cell\'s reports this long after its power changed\n'
     'static int g_fastEmbbGuard = 1;        // v2: no setting with predicted eMBB loss above all-default\n'
     'static double g_fmLoadA[2] = {0.0, 0.0}, g_fmLoadB[2] = {0.0, 0.0}; // v2 load term per class (0 urllc, 1 embb)\n'
     'static double g_fmBwHz = 20e6;\n'),
    ('        if (st != g_fastCellSite.end() && st->second < 12 && st->second < g_curTx.size())\n',
     '        if (st != g_fastCellSite.end() && st->second < 12 && st->second < g_curTx.size() &&\n'
     '            (st->second >= g_fastLast.size() || Simulator::Now().GetSeconds() - g_fastLast[st->second] >= g_fastSettleMs / 1000.0))\n'),
    (OLD_FC, NEW_FC),
    (OLD_DEC, NEW_DEC),
    ('        else if (key == "cent")\n',
     '        else if (key == "load" && f.size() > 2)\n        {\n            const int c = f[0] == "embb" ? 1 : 0;\n'
     '            g_fmLoadA[c] = std::stod(f[1]);\n            g_fmLoadB[c] = std::stod(f[2]);\n        }\n'
     '        else if (key == "bandwidth_hz" && !f.empty())\n        {\n            g_fmBwHz = std::stod(f[0]);\n        }\n'
     '        else if (key == "cent")\n'),
    ('    cmd.AddValue("fastMinOff",',
     '    cmd.AddValue("fastSettleMs", "v2: ignore a cell\'s reports this long after its power changed (ms)", g_fastSettleMs);\n'
     '    cmd.AddValue("fastEmbbGuard", "v2: 1 = no setting with predicted eMBB loss above all-default", g_fastEmbbGuard);\n'
     '    cmd.AddValue("fastMinOff",'),
    ('std::cout << "fast layer ON: mode " << g_fastMode << ", tick "',
     'std::cout << "fast layer v2 ON: mode " << g_fastMode << ", settle " << g_fastSettleMs << " ms, eMBB guard " << g_fastEmbbGuard << ", tick "'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_fast2'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
