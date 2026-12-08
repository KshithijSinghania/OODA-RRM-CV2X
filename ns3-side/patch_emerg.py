#!/usr/bin/env python3
"""Emergency vehicles by role, any number (L4), and their uplink status messages reported to the controller (L3).
Apply AFTER patch_mc.py / patch_split.py.  usage:  python3 patch_emerg.py scratch/indore-nr-12cell.cc   then ./ns3 build

* --emergencyIds=ID1,ID2,...  every listed vehicle is an emergency vehicle (alert-rate traffic for itself, alert-zone
  traffic for vehicles within --alertRadius of ANY emergency vehicle on the road, priority marking as before).
  --ambulanceId still works and is added to the list, so old command lines behave exactly as before.
  The list comes from the SUMO route files by vehicle class (emergency_ids.py), not from a hand-typed name.
* req_KKKK_ue.csv gets two columns (needs --multiClass=1, which carries the vehicles' URLLC uplink status messages):
    cam_rx    status messages (URLLC uplink, port 12000+i) received by the network from that vehicle in the window
    cam_role  the role the vehicle declares in those messages ('emergency' or 'none'); the controller may only use it
              when cam_rx > 0, i.e. when the network actually received a message (L3, --live_detect cam)
Writes .bak_emerg first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_emIds' in s: sys.exit('already patched')
if 'g_mc' not in s: sys.exit('apply patch_mc.py first')

UPD_OLD = '''    const double now = Simulator::Now().GetSeconds();
    const bool ambOn = g_amb && now >= g_amb->front().t && now < g_amb->back().t;
    Vector ap(0, 0, 0);
    if (ambOn)
    {
        ap = PosAt(*g_amb, now);
    }
    for (const auto& c : g_clis)
    {
        double rate = g_baseRate;
        bool urgent = false; // emergency vehicle, or a vehicle inside its alert zone (alert-rate traffic)
        if (ambOn)
        {
            if (c.isAmb)
            {
                rate = g_ambRate;
                urgent = true;
            }
            else if (now >= c.tr->front().t && now < c.tr->back().t)
            {
                const Vector pp = PosAt(*c.tr, now);
                if (std::hypot(pp.x - ap.x, pp.y - ap.y) <= g_alertR)
                {
                    rate = g_alertRate;
                    urgent = true;
                }
            }
        }
'''
UPD_NEW = '''    const double now = Simulator::Now().GetSeconds();
    std::vector<Vector> aps; // positions of the emergency vehicles on the road now
    for (const Traj* t : g_ambs)
    {
        if (now >= t->front().t && now < t->back().t)
        {
            aps.push_back(PosAt(*t, now));
        }
    }
    const bool ambOn = !aps.empty();
    for (const auto& c : g_clis)
    {
        double rate = g_baseRate;
        bool urgent = false; // emergency vehicle, or a vehicle inside the alert zone of any emergency vehicle
        if (ambOn && now >= c.tr->front().t && now < c.tr->back().t)
        {
            if (c.isAmb)
            {
                rate = g_ambRate;
                urgent = true;
            }
            else
            {
                const Vector pp = PosAt(*c.tr, now);
                for (const auto& ap : aps)
                {
                    if (std::hypot(pp.x - ap.x, pp.y - ap.y) <= g_alertR)
                    {
                        rate = g_alertRate;
                        urgent = true;
                        break;
                    }
                }
            }
        }
'''

SETUP_OLD = '''    if (!ambId.empty() && g_traj.count(ambId))
    {
        g_amb = &g_traj.at(ambId);
'''
SETUP_NEW = '''    for (const auto& eid : g_emIds)
    {
        if (g_traj.count(eid))
        {
            g_ambs.push_back(&g_traj.at(eid));
        }
    }
    if (!g_ambs.empty())
    {
        g_amb = g_ambs.front();
'''

reps = [
    ('static const Traj* g_amb = nullptr;\n',
     'static const Traj* g_amb = nullptr;      // first emergency vehicle\n'
     'static std::vector<const Traj*> g_ambs; // all emergency vehicles with a trajectory (patch_emerg.py)\n'
     'static std::set<std::string> g_emIds;   // --emergencyIds (+ --ambulanceId)\n'
     'static std::vector<double> g_camRx;     // per vehicle: status messages (URLLC uplink) received this window\n'),
    (UPD_OLD, UPD_NEW),
    ('            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds()};\n',
     '            pv = {double(fs.txPackets), double(fs.rxPackets), double(fs.txBytes), double(fs.rxBytes), fs.delaySum.GetSeconds()};\n'
     '            if (cls == "urllc" && dir == "ul" && i < g_camRx.size())\n            {\n                g_camRx[i] += rxP; // status messages that reached the network\n            }\n'),
    ('    if (g_mc)\n    {\n        static std::map<FlowId, std::array<double, 5>> prevCls; // txP, rxP, txB, rxB, delaySum\n',
     '    g_camRx.assign(g_ctx.ids.size(), 0.0);\n'
     '    if (g_mc)\n    {\n        static std::map<FlowId, std::array<double, 5>> prevCls; // txP, rxP, txB, rxB, delaySum\n'),
    ('<< "," << PrioDelta(i) << "\\n";',
     '<< "," << PrioDelta(i) << "," << (i < g_camRx.size() ? g_camRx[i] : 0.0) << "," << (g_emIds.count(g_ctx.ids[i]) ? "emergency" : "none") << "\\n";'),
    (',speed_mps,prio_pkts\\n"', ',speed_mps,prio_pkts,cam_rx,cam_role\\n"'),
    ('    std::string ambId; // empty = no ambulance behaviour (S1-S3, S5, S6 unchanged)\n',
     '    std::string ambId; // empty = no ambulance behaviour (S1-S3, S5, S6 unchanged)\n    std::string emergencyIds; // comma-separated emergency vehicles (patch_emerg.py)\n'),
    ('    cmd.AddValue("ambulanceId", "vehicle_id of the ambulance; enables the S4 alert-traffic rule", ambId);\n',
     '    cmd.AddValue("ambulanceId", "vehicle_id of the ambulance; enables the S4 alert-traffic rule", ambId);\n'
     '    cmd.AddValue("emergencyIds", "comma-separated emergency vehicle ids (from the route files by vehicle class: emergency_ids.py)", emergencyIds);\n'),
    ('    g_uePowOn = uePowCtrl;\n',
     '    g_uePowOn = uePowCtrl;\n'
     '    {\n        std::stringstream es(emergencyIds);\n        std::string e;\n        while (std::getline(es, e, \',\'))\n        {\n'
     '            if (!e.empty())\n            {\n                g_emIds.insert(e);\n            }\n        }\n'
     '        if (!ambId.empty())\n        {\n            g_emIds.insert(ambId);\n        }\n    }\n'),
    ('                    c.isAmb = ids[i] == ambId;\n', '                    c.isAmb = g_emIds.count(ids[i]) > 0;\n'),
    ('ids[i] == ambId});', 'g_emIds.count(ids[i]) > 0});'),
    (SETUP_OLD, SETUP_NEW),
    ('        std::cout << "ambulance alert rule ON for " << ambId << " (radius "',
     '        std::cout << "emergency alert rule ON for " << g_ambs.size() << " emergency vehicle(s) (radius "'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
n = s.count('                if (!ambId.empty())\n')
if n != 2: sys.exit(f'expected 2 client checks, found {n} (send me the file)')
s = s.replace('                if (!ambId.empty())\n', '                if (!g_emIds.empty())\n')
shutil.copy(p, p + '.bak_emerg'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
