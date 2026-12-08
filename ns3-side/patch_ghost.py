#!/usr/bin/env python3
"""Fix ghost vehicles in indore-nr-12cell.cc: a vehicle whose last trajectory point lies before its (>=1.0 s) traffic start
got Stop < Start, so ns-3 never stopped it. Now such vehicles get no client application at all.
usage: python3 patch_ghost.py scratch/indore-nr-12cell.cc      (writes a .bak copy first)"""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
old = """        ApplicationContainer ca = client.Install(remoteHost);
        ca.Start(Seconds(std::max(1.0, tr.front().t) + i * 0.001));
        ca.Stop(Seconds(tr.back().t));
"""
new = """        const double caStart = std::max(1.0, tr.front().t) + i * 0.001;
        if (tr.back().t > caStart) // else the vehicle left before its traffic could start: no sender (was: Stop<Start => ghost)
        {
            ApplicationContainer ca = client.Install(remoteHost);
            ca.Start(Seconds(caStart));
            ca.Stop(Seconds(tr.back().t));
        }
"""
if s.count(old) != 1:
    sys.exit("expected block not found exactly once; file differs from the one I saw - send me lines around 'client.Install(remoteHost)'")
shutil.copy(p, p + ".bak"); open(p, "w").write(s.replace(old, new)); print("patched", p, "(backup:", p + ".bak)")
