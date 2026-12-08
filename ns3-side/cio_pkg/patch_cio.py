#!/usr/bin/env python3
"""Cell individual offsets (CIO) for handover, set by the OODA loop. Scenario only (5G-LENA's NrUeRrc already applies a per-cell
offset in its A3 check: Mn + Ocn - Hys > Mp + Ocp + Off). Apply after patch_nouedrop_sc.py.
usage:  python3 cio_pkg/patch_cio.py scratch/indore-nr-12cell.cc   then ./ns3 build
  every closed-loop window (with --ctrlDir): ns-3 also writes req_KKKK_load.csv (site, vehicles, mean eMBB DL queue bytes per demand
      slot, max URLLC DL head-of-line delay, CIO in force), read-only, before req_KKKK.ready.
  --cioCtrl=1   (needs --ctrlDir) after resp_KKKK.csv, read cio_KKKK.csv ('site,cio_db'; missing = keep) and set that offset for the
                site's cell in every vehicle's RRC. Negative = vehicles leave that cell sooner and enter it later.
  --cioFixed=S:DB[,S:DB]  CHECK arm only (no loop): fixed offsets from the start, e.g. --cioFixed=0:-9
  Neither: unchanged behaviour. Log <outPrefix>_cio_5s.csv: k,t_end,site,cio_db (one line per site per window).
Writes .bak_cio first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_cioCtrl' in s: sys.exit('already patched')
for need in ('g_qRule', 'NrGnbRrc::s_noUeDrops'):
    if need not in s: sys.exit(f'{need} missing: apply patch_qrule.py and patch_nouedrop_sc.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- cell individual offsets (patch_cio.py) */
static bool g_cioCtrl = false;          // --cioCtrl=1: offsets from the loop (cio_KKKK.csv)
static std::string g_cioFixed;          // --cioFixed=S:DB,...: check arm, fixed offsets
static std::map<uint32_t, double> g_cio; // site -> offset dB in force
struct CioAcc
{
    double ticks = 0, be = 0, holMax = 0, veh = 0;
};
static std::map<uint32_t, CioAcc> g_cioAcc; // site -> load over the current 5 s window (from the 100 ms tick)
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

'''

reps = [
    ('/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */\nstatic uint32_t\nSiteOfCell(uint16_t cell)\n',
     GLOBALS + '/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */\nstatic uint32_t\nSiteOfCell(uint16_t cell)\n'),
    ('            w.be += be;\n',
     '            w.be += be;\n'
     '            {\n                CioAcc& ca = g_cioAcc[st]; // patch_cio.py\n                ca.ticks += 1;\n                ca.be += be;\n'
     '                ca.holMax = std::max(ca.holMax, q.hol);\n                ca.veh += g_b2Veh.count(st) ? g_b2Veh[st] : 0; // connected vehicles, every class\n            }\n'),
    ('        std::rename(CtrlPath(b + "_ue.tmp").c_str(), CtrlPath(b + "_ue.csv").c_str());\n',
     '        std::rename(CtrlPath(b + "_ue.tmp").c_str(), CtrlPath(b + "_ue.csv").c_str());\n'
     '        {\n            std::ofstream lf(CtrlPath(b + "_load.tmp")); // patch_cio.py: load per site for the loop\n'
     '            lf << std::fixed << std::setprecision(3) << "site,vehicles,embb_q_bytes,urllc_hol_ms_max,cio_db\\n";\n'
     '            for (uint32_t c = 0; c < N_SITES; ++c)\n            {\n'
     '                const CioAcc& ca = g_cioAcc[c];\n'
     '                lf << c << "," << (ca.ticks > 0 ? ca.veh / ca.ticks : 0.0) << "," << (ca.ticks > 0 ? ca.be / ca.ticks : 0.0) << "," << ca.holMax << ","\n'
     '                   << (g_cio.count(c) ? g_cio[c] : 0.0) << "\\n";\n            }\n        }\n'
     '        std::rename(CtrlPath(b + "_load.tmp").c_str(), CtrlPath(b + "_load.csv").c_str());\n'
     '        g_cioAcc.clear();\n'),
    ('        const int nch = CtrlWaitApply(k);\n',
     '        const int nch = CtrlWaitApply(k);\n'
     '        if (g_cioCtrl) // patch_cio.py: the loop\'s offsets for the next window\n        {\n'
     '            char cb[64];\n            std::snprintf(cb, sizeof(cb), "cio_%04u.csv", k);\n'
     '            std::ifstream cin_(CtrlPath(cb));\n'
     '            if (cin_)\n            {\n                g_cio.clear();\n                std::string cl;\n                std::getline(cin_, cl); // header\n'
     '                while (std::getline(cin_, cl))\n                {\n'
     '                    if (!cl.empty() && cl.back() == \'\\r\')\n                    {\n                        cl.pop_back();\n                    }\n'
     '                    const auto comma = cl.find(\',\');\n'
     '                    if (comma != std::string::npos && comma + 1 < cl.size())\n                    {\n'
     '                        g_cio[(uint32_t)std::stoul(cl.substr(0, comma))] = std::stod(cl.substr(comma + 1));\n                    }\n                }\n'
     '                CioApply();\n            }\n'
     '            for (uint32_t c = 0; c < N_SITES; ++c)\n            {\n'
     '                g_cioLog << k << "," << we + g_tOffset << "," << c << "," << (g_cio.count(c) ? g_cio[c] : 0.0) << "\\n";\n            }\n'
     '            g_cioLog.flush();\n        }\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("cioCtrl", "1 = handover cell offsets per site from the loop (cio_KKKK.csv; needs --ctrlDir; patch_cio.py)", g_cioCtrl);\n'
     '    cmd.AddValue("cioFixed", "CHECK arm: fixed handover cell offsets, e.g. 0:-9 (site:dB, comma separated; patch_cio.py)", g_cioFixed);\n'
     '    cmd.AddValue("diag",'),
    ('    if ((g_ufAll || g_qRule) && !g_olla)\n',
     '    if (g_cioCtrl && !g_cioFixed.empty())\n    {\n        NS_FATAL_ERROR("--cioCtrl and --cioFixed are separate arms");\n    }\n'
     '    if (g_cioCtrl || !g_cioFixed.empty())\n    {\n'
     '        if (g_cioCtrl && ctrlDir.empty())\n        {\n            NS_FATAL_ERROR("--cioCtrl=1 needs --ctrlDir");\n        }\n'
     '        std::stringstream fs(g_cioFixed);\n        std::string tok;\n'
     '        while (std::getline(fs, tok, \',\'))\n        {\n            const auto c = tok.find(\':\');\n'
     '            if (c == std::string::npos)\n            {\n                NS_FATAL_ERROR("--cioFixed wants site:dB pairs, got " << tok);\n            }\n'
     '            g_cio[(uint32_t)std::stoul(tok.substr(0, c))] = std::stod(tok.substr(c + 1));\n        }\n'
     '        g_cioLog.open(outPrefix + "_cio_5s.csv");\n        g_cioLog << std::fixed << std::setprecision(3) << "k,t_end,site,cio_db\\n";\n'
     '        std::cout << "CIO: " << (g_cioCtrl ? "from the loop (cio_KKKK.csv)" : "fixed " + g_cioFixed) << std::endl;\n    }\n'
     '    if ((g_ufAll || g_qRule) && !g_olla)\n'),
    ('    Simulator::Run();\n',
     '    if (!g_cio.empty())\n    {\n        Simulator::Schedule(Seconds(0.0), &CioApply); // patch_cio.py: fixed check arm\n    }\n'
     '    Simulator::Run();\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_cio'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
