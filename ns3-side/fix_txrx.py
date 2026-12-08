import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'TX while RX (' in s: sys.exit('already fixed')
old = 'NS_FATAL_ERROR("Cannot TX while RX.");\n        break;'
n = s.count(old)
if n != 4: sys.exit(f'expected 4 checks, found {n} (send me the file)')
for i, lab in enumerate(['data', 'DL ctrl', 'CSI-RS', 'UL ctrl']):
    v = 's_txrx' + str(i)
    new = ('{ static uint64_t ' + v + ' = 0; ++' + v + '; if ((' + v + ' & (' + v + ' - 1)) == 0) { std::clog << "NR overlap dropped: TX while RX ('
           + lab + ') (count " << ' + v + ' << ")" << std::endl; } }\n        return; // transmission dropped, run continues')
    s = s.replace(old, new, 1)
shutil.copy(p, p + '.bak_txrx'); open(p, 'w').write(s); print('fixed 4 checks in', p)
