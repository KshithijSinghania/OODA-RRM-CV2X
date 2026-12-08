#!/usr/bin/env python3
"""Check C4: optional fixed TDD slot pattern. Scenario only; apply after patch_p1.py.
usage:  python3 patch_tdd.py scratch/indore-nr-12cell.cc   then ./ns3 build
--tddPattern="DL|DL|DL|F|UL|"  (DDDSU, a common NR TDD pattern) sets the gNB slot pattern for every cell.
Empty (default) = 5G-LENA default "F|F|F|F|F|F|F|F|F|F|" (all flexible), i.e. everything exactly as before.
Writes .bak_tdd first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'tddPattern' in s: sys.exit('already patched')
if 'g_profile' not in s: sys.exit('apply patch_p1.py first')
reps = [
    ('    uint32_t numerology = 0, percPkt = 1600;\n',
     '    uint32_t numerology = 0, percPkt = 1600;\n    std::string tddPattern; // patch_tdd.py: empty = 5G-LENA default (all flexible)\n'),
    ('    cmd.AddValue("profile",',
     '    cmd.AddValue("tddPattern", "gNB TDD slot pattern, e.g. DL|DL|DL|F|UL| (empty = all flexible; patch_tdd.py)", tddPattern);\n'
     '    cmd.AddValue("profile",'),
    ('    nrHelper->SetGnbPhyAttribute("Numerology", UintegerValue(numerology)); // patch_p1.py (default 0)\n',
     '    nrHelper->SetGnbPhyAttribute("Numerology", UintegerValue(numerology)); // patch_p1.py (default 0)\n'
     '    if (!tddPattern.empty())\n    {\n        nrHelper->SetGnbPhyAttribute("Pattern", StringValue(tddPattern)); // [NR-API] patch_tdd.py\n'
     '        std::cout << "TDD pattern " << tddPattern << std::endl;\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_tdd'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
