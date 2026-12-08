#!/usr/bin/env python3
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'firstBytes' in s: sys.exit('already fixed')
R = [("        std::map<uint16_t, uint32_t> secondBytes;\n", "        std::map<uint16_t, uint32_t> firstBytes, secondBytes;\n"),
     ("                secondBytes[u.first->m_rnti] = embbFirst ? bu : be;\n",
      "                firstBytes[u.first->m_rnti] = f;\n                secondBytes[u.first->m_rnti] = embbFirst ? bu : be;\n"),
     ("                const uint32_t have = u.first->m_dlRBG.empty() ? 0 : u.first->m_dlTbSize;\n",
      "                // bytes pass 1 actually serves for the first class (its symbols may carry more than that class needs)\n"
      "                const uint32_t have = std::min(u.first->m_dlRBG.empty() ? 0u : u.first->m_dlTbSize, firstBytes[u.first->m_rnti]);\n")]
for a, b in R:
    if s.count(a) != 1: sys.exit('anchor not found exactly once:\n' + a[:100] + '\n(send me the file)')
    s = s.replace(a, b)
shutil.copy(p, p + '.bak_fixsplit'); open(p, 'w').write(s); print('fixed', p, '- now: ./ns3 build')
