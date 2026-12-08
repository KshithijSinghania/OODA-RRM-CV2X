#!/usr/bin/env python3
"""Rule enforcer R0 + fixed 'URLLC-first everywhere' arm. Scenario only. Apply after patch_uldiag.py.
usage:  python3 patch_qrule.py scratch/indore-nr-12cell.cc   then ./ns3 build
Values fixed before any run (2026-12-02; design doc 'Enforcer v2'; B* labelled post-hoc: placed between the mean eMBB
queue measured in P1 (0.85 KB) and P0 (6.8 KB) on development seeds):
  --ufAll=1  FIXED arm: URLLC first (URLLC:eMBB symbols 3:1, eMBB keeps >= 25 % when it has data) in EVERY site, always.
  --qRule=1  RULE R0 (a controller): every 100 ms, per site, URLLC first is switched ON when
                 mean queued eMBB DL bytes per scheduling slot in the last 100 ms  > QR_EMBB_Q = 4096 B   or
                 largest URLLC DL head-of-line delay in the last 100 ms            > QR_HOL_MS = 50 ms (TS 23.501 V2X budget)
             and OFF otherwise; a site changes at most once per QR_HOLD_S = 1 s. Off = the plan's split (or none).
  Neither flag: unchanged behaviour (checked by comparing a run before and after this patch).
Output with --olla=1 (every arm, logging only): <outPrefix>_rule_5s.csv per site and 5 s window:
  site,window_start,window_end,urllc_first_share,switches,embb_q_bytes,urllc_hol_ms_mean,urllc_hol_ms_max
Writes .bak_qrule first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_qRule' in s: sys.exit('already patched')
for need in ('g_b2UrllcFirst', 'g_ulDiag'):
    if need not in s: sys.exit(f'{need} missing: apply patch_b2.py ... patch_uldiag.py first')

GLOBALS = r'''/* ---------------------------------------------------------------- rule enforcer R0 (patch_qrule.py) */
static bool g_ufAll = false;  // --ufAll=1: fixed arm, URLLC first in every site
static bool g_qRule = false;  // --qRule=1: rule R0
static constexpr double QR_EMBB_Q = 4096.0, QR_HOL_MS = 50.0, QR_HOLD_S = 1.0;
struct QrTick
{
    double slots = 0, be = 0, hol = 0; // per 100 ms tick: demand slots, eMBB bytes summed over slots, max URLLC HOL (ms)
};
struct QrWin
{
    double ticks = 0, on = 0, sw = 0, be = 0, hol = 0, holMax = 0;
};
static std::map<uint32_t, QrTick> g_qrTick;
static std::map<uint32_t, QrWin> g_qrWin;
static std::set<uint32_t> g_qrOn;           // sites where R0 has URLLC first on
static std::map<uint32_t, double> g_qrLast; // site -> time of the last change
static std::ofstream g_qrLog;

'''

reps = [
    ('static const OodaPrb B2_URLLC_FIRST{0.75, 0.25, 0.0, false};\n',
     'static const OodaPrb B2_URLLC_FIRST{0.75, 0.25, 0.0, false};\n' + GLOBALS),
    ('    if (g_b2UrllcFirst && g_b2Busy.count(site))\n',
     '    if (g_ufAll || (g_qRule && g_qrOn.count(site)))\n    {\n'
     '        return &B2_URLLC_FIRST; // patch_qrule.py: fixed arm or rule R0\n    }\n'
     '    if (g_b2UrllcFirst && g_b2Busy.count(site))\n'),
    # per-slot measurement (inside the existing load accounting, which runs only with --olla=1)
    ('            a.slots += 1;\n',
     '            a.slots += 1;\n            g_qrTick[b2Site].slots += 1; // patch_qrule.py\n'),
    ('                            (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? a.be : a.bu) += x;\n',
     '                            (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? a.be : a.bu) += x;\n'
     '                            QrTick& q = g_qrTick[b2Site]; // patch_qrule.py\n'
     '                            if (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI)\n                            {\n'
     '                                q.be += x;\n                            }\n'
     '                            else if (x > 0.0)\n                            {\n'
     '                                q.hol = std::max(q.hol, static_cast<double>(lcg.second->GetLC(lcId)->m_rlcTransmissionQueueHolDelay));\n'
     '                            }\n'),
    # decision every 100 ms (end of the link-adaptation tick)
    ('    Simulator::Schedule(MilliSeconds(100), &LaTick);\n',
     '    {\n        const double qrNow = Simulator::Now().GetSeconds(); // patch_qrule.py: rule R0 + logging\n'
     '        for (uint32_t st = 0; st < 12; ++st)\n        {\n'
     '            QrTick& q = g_qrTick[st];\n'
     '            const double be = q.slots > 0 ? q.be / q.slots : 0.0;\n'
     '            if (g_qRule)\n            {\n'
     '                const bool want = be > QR_EMBB_Q || q.hol > QR_HOL_MS;\n'
     '                const bool on = g_qrOn.count(st) > 0;\n'
     '                const auto last = g_qrLast.find(st);\n'
     '                if (want != on && (last == g_qrLast.end() || qrNow - last->second >= QR_HOLD_S - 1e-9))\n                {\n'
     '                    if (want)\n                    {\n                        g_qrOn.insert(st);\n                    }\n'
     '                    else\n                    {\n                        g_qrOn.erase(st);\n                    }\n'
     '                    g_qrLast[st] = qrNow;\n                    g_qrWin[st].sw += 1;\n                }\n            }\n'
     '            QrWin& w = g_qrWin[st];\n            w.ticks += 1;\n'
     '            w.on += (g_ufAll || g_qrOn.count(st)) ? 1 : 0;\n'
     '            w.be += be;\n            w.hol += q.hol;\n            w.holMax = std::max(w.holMax, q.hol);\n'
     '            q = QrTick();\n        }\n    }\n'
     '    Simulator::Schedule(MilliSeconds(100), &LaTick);\n'),
    ('LaDump(double ws)\n{\n    const double we = ws + WINDOW_SIZE;\n',
     'LaDump(double ws)\n{\n    const double we = ws + WINDOW_SIZE;\n'
     '    for (auto& [st, w] : g_qrWin) // patch_qrule.py\n    {\n        if (w.ticks > 0 && g_qrLog.is_open())\n        {\n'
     '            g_qrLog << st << "," << ws + g_tOffset << "," << we + g_tOffset << "," << w.on / w.ticks << "," << w.sw << ","\n'
     '                    << w.be / w.ticks << "," << w.hol / w.ticks << "," << w.holMax << "\\n";\n'
     '        }\n        w = QrWin();\n    }\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("ufAll", "1 = fixed arm: URLLC first (3:1) in every site, always (patch_qrule.py; needs --olla=1)", g_ufAll);\n'
     '    cmd.AddValue("qRule", "1 = rule R0: URLLC first per site when eMBB queue > 4 KB or URLLC HOL > 50 ms (patch_qrule.py; needs --olla=1)", g_qRule);\n'
     '    cmd.AddValue("diag",'),
    ('    if (g_ulDiag || g_ulOlla)\n    {\n',
     '    if ((g_ufAll || g_qRule) && !g_olla)\n    {\n        NS_FATAL_ERROR("--ufAll/--qRule need --olla=1");\n    }\n'
     '    if (g_ufAll && g_qRule)\n    {\n        NS_FATAL_ERROR("--ufAll and --qRule are separate arms");\n    }\n'
     '    if (g_olla)\n    {\n'
     '        g_qrLog.open(outPrefix + "_rule_5s.csv");\n'
     '        g_qrLog << std::fixed << std::setprecision(4)\n'
     '                << "site,window_start,window_end,urllc_first_share,switches,embb_q_bytes,urllc_hol_ms_mean,urllc_hol_ms_max\\n";\n'
     '        std::cout << "R0: ufAll " << g_ufAll << ", qRule " << g_qRule << " (eMBB queue > " << QR_EMBB_Q << " B or URLLC HOL > "\n'
     '                  << QR_HOL_MS << " ms, hold " << QR_HOLD_S << " s)" << std::endl;\n'
     '    }\n'
     '    if (g_ulDiag || g_ulOlla)\n    {\n'),
    ('    NrMacSchedulerNs3::s_ulOllaLog = nullptr; // patch_uldiag.py\n',
     '    NrMacSchedulerNs3::s_ulOllaLog = nullptr; // patch_uldiag.py\n    if (g_qrLog.is_open())\n    {\n        g_qrLog.close();\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_qrule'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
