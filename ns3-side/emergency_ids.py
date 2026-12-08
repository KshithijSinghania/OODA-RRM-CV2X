#!/usr/bin/env python3
"""Emergency vehicles in SUMO route files, by vehicle class (vClass emergency/authority; a type id containing
'emerg'/'ambul' as a fallback) -- the same rule live_observe.py uses. Prints a comma-separated id list for ns-3
--emergencyIds.   usage: python3 emergency_ids.py route1.rou.xml [route2.rou.xml ...]"""
import re, sys, xml.etree.ElementTree as ET
CL, RX = {'emergency', 'authority'}, re.compile('emerg|ambul', re.I)
vt, vv = {}, {}
for p in sys.argv[1:]:
    for el in ET.parse(p).getroot().iter():
        t = el.tag.split('}')[-1]
        if t == 'vType': vt[el.get('id', '')] = el.get('vClass', '') in CL or bool(RX.search(el.get('id', '')))
        elif t in ('vehicle', 'trip', 'flow'): vv[el.get('id')] = el.get('type', 'DEFAULT_VEHTYPE')
print(','.join(sorted(v for v, t in vv.items() if vt.get(t, bool(RX.search(t))))))
