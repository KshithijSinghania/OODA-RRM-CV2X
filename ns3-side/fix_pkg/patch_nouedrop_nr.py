#!/usr/bin/env python3
"""Fix a 5G-LENA crash (library side). usage (in ~/ns3/cl/ns-3.48):  python3 fix_pkg/patch_nouedrop_nr.py contrib/nr   then ./ns3 build
Bug: NrGnbRrc::SendData() looks up the vehicle's context by RNTI; GetUeManager() returns nullptr when that context no longer
exists at this gNB (a downlink packet still in flight from the core after the vehicle's context was removed, e.g. around a
handover), and SendData() then calls a method on the null pointer -> segmentation fault (D50 runs on_s4, r0_s6).
Fix: drop that packet (it is counted as lost, as the delivery would fail anyway) and count it in NrGnbRrc::s_noUeDrops.
Only the case that crashed before is affected: every run that completed before gives identical results.
Writes .bak_nouedrop copies first; refuses to run twice."""
import os, shutil, sys
d = os.path.join(sys.argv[1], 'model') if len(sys.argv) > 1 else 'contrib/nr/model'
def patch(name, reps):
    p = os.path.join(d, name); s = open(p).read()
    if 'patch_nouedrop_nr' in s: sys.exit(f'{p}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{p}: anchor not found exactly once ({s.count(old)}):\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(p, p + '.bak_nouedrop'); open(p, 'w').write(s); print('patched', p)
patch('nr-gnb-rrc.h', [
    ('    bool SendData(Ptr<Packet> p);\n',
     '    bool SendData(Ptr<Packet> p);\n'
     '    /// downlink packets dropped because the vehicle\'s context was gone (patch_nouedrop_nr.py)\n'
     '    static uint64_t s_noUeDrops;\n'),
])
patch('nr-gnb-rrc.cc', [
    ('    Ptr<NrUeManager> ueManager = GetUeManager(tag.GetRnti());\n',
     '    Ptr<NrUeManager> ueManager = GetUeManager(tag.GetRnti());\n'
     '    if (!ueManager) // patch_nouedrop_nr.py: context gone (e.g. around a handover); was a null-pointer crash\n    {\n'
     '        ++s_noUeDrops;\n        return true;\n    }\n'),
    ('NS_LOG_COMPONENT_DEFINE("NrGnbRrc");\n',
     'NS_LOG_COMPONENT_DEFINE("NrGnbRrc");\n\nuint64_t NrGnbRrc::s_noUeDrops = 0; // patch_nouedrop_nr.py\n'),
])
print('done - now: ./ns3 build')
