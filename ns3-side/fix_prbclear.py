import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_prb.clear()' in s: sys.exit('already fixed')
a = '                std::ifstream rin(CtrlPath(rb)); // written by the controller before resp_k; missing = keep\n'
b = a + '                if (rin)\n                {\n                    g_prb.clear(); // the file lists every site that has a split now\n                }\n'
if s.count(a) != 1: sys.exit('anchor not found exactly once (send me the file)')
s = s.replace(a, b)
shutil.copy(p, p + '.bak_prbclear'); open(p, 'w').write(s); print('fixed', p)
