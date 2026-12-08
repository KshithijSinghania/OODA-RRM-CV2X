#!/usr/bin/env python3
"""Scenario side of patch_nouedrop_nr.py: prints how many downlink packets were dropped for a missing context.
usage:  python3 fix_pkg/patch_nouedrop_sc.py scratch/indore-nr-12cell.cc   then ./ns3 build"""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'NrGnbRrc::s_noUeDrops' in s: sys.exit('already patched')
old = '    Simulator::Run();\n'
if s.count(old) != 1: sys.exit('anchor not found exactly once (send me the file)')
s = s.replace(old, old + '    std::cout << "gNB downlink packets dropped, vehicle context gone: " << NrGnbRrc::s_noUeDrops << std::endl; // patch_nouedrop_sc.py\n')
shutil.copy(p, p + '.bak_nouedrop'); open(p, 'w').write(s); print('patched', p, '- now: ./ns3 build')
