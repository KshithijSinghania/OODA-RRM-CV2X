#!/usr/bin/env python3
"""Focused offset exploration (round 2). Scenario only. Apply after obs_pkg/patch_obs.py.
usage:  python3 exp2_pkg/patch_explore2.py scratch/indore-nr-12cell.cc   then ./ns3 build
  --expSites=0,2      with --cioExplore: explore only these sites (still only while busy, >= 20 vehicles); empty = every busy site
  --expHoldMin=N --expHoldMax=M   hold of each drawn offset, in 5 s windows (default 2 and 6, as round 1)
Fixed for round 2 (2026-12-04, before any run): sites 0,2; hold 4-10 windows (20-50 s); offsets {0,-3,-6,-9} dB as before.
Defaults reproduce round 1 exactly. Writes .bak_exp2 first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_expSites' in s: sys.exit('already patched')
if 'g_cioExplore' not in s: sys.exit('apply obs_pkg/patch_obs.py first')
reps = [
    ('static std::mt19937 g_expRng;\n',
     'static std::mt19937 g_expRng;\nstatic std::string g_expSitesStr;      // --expSites (patch_explore2.py)\nstatic std::set<uint32_t> g_expSites;\n'
     'static int g_expHoldMin = 2, g_expHoldMax = 6; // --expHoldMin/--expHoldMax, windows\n'),
    ('                const bool busy = g_cioLastVeh.count(c) && g_cioLastVeh[c] >= EXPLORE_MIN_VEH;\n',
     '                const bool busy = g_cioLastVeh.count(c) && g_cioLastVeh[c] >= EXPLORE_MIN_VEH && (g_expSites.empty() || g_expSites.count(c));\n'),
    ('                    g_expHold[c] = 2 + static_cast<int>(g_expRng() % 5);\n',
     '                    g_expHold[c] = g_expHoldMin + static_cast<int>(g_expRng() % static_cast<uint32_t>(g_expHoldMax - g_expHoldMin + 1));\n'),
    ('        g_expRng.seed(g_cioExplore);\n',
     '        g_expRng.seed(g_cioExplore);\n'
     '        {\n            std::stringstream es(g_expSitesStr);\n            std::string t;\n'
     '            while (std::getline(es, t, \',\'))\n            {\n                if (!t.empty())\n                {\n                    g_expSites.insert((uint32_t)std::stoul(t));\n                }\n            }\n        }\n'
     '        if (g_expHoldMin < 1 || g_expHoldMax < g_expHoldMin)\n        {\n            NS_FATAL_ERROR("--expHoldMin/--expHoldMax: need 1 <= min <= max");\n        }\n'
     '        std::cout << "exploration round 2 settings: sites " << (g_expSitesStr.empty() ? std::string("all busy") : g_expSitesStr) << ", hold "\n'
     '                  << g_expHoldMin << "-" << g_expHoldMax << " windows" << std::endl;\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("expSites", "with --cioExplore: explore only these sites, e.g. 0,2 (patch_explore2.py)", g_expSitesStr);\n'
     '    cmd.AddValue("expHoldMin", "with --cioExplore: shortest hold, windows (default 2)", g_expHoldMin);\n'
     '    cmd.AddValue("expHoldMax", "with --cioExplore: longest hold, windows (default 6)", g_expHoldMax);\n'
     '    cmd.AddValue("diag",'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_exp2'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
