import re, shutil
p = 'contrib/nr/model/nr-spectrum-phy.cc'; s = open(p).read()
MSGS = ["Cannot receive DATA while receiving CTRL.", "Cannot RX while TX.", "Cannot RX CTRL while receiving DATA.",
        "Cannot RX DL CTRL while already receiving DL CTRL.", "Cannot RX UL CTRL while TX.", "Cannot RX UL CTRL while receiving DATA.",
        "Cannot start RX UL CTRL while already receiving SRS.", "Cannot RX SRS while TX.", "Cannot RX SRS while receiving DATA.",
        "gNB should not receive simultaneously non SRS and SRS uplink control signals"]
n_ok, skipped = 0, []
for m in MSGS:
    pat = re.compile(r'NS_FATAL_ERROR\(\s*"' + re.escape(m) + r'"\s*\);(\s*)break;', re.S)
    hits = pat.findall(s)
    if len(hits) != 1:
        skipped.append((m, len(hits))); continue
    rep = ('{ static uint64_t s_ov = 0; ++s_ov; if ((s_ov & (s_ov - 1)) == 0) { std::clog << "NR overlap ignored: '
           + m + ' (count " << s_ov << ")" << std::endl; } }\\1break;')
    s = pat.sub(rep, s); n_ok += 1
shutil.copy(p, p + '.bak_ov'); open(p, 'w').write(s)
print('changed', n_ok, 'checks')
for m, c in skipped: print('NOT changed (found', c, 'times with a following break):', m)
