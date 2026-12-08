#!/usr/bin/env python3
"""Uplink outer-loop link adaptation (UL OLLA) for 5G-LENA. Library side. Needs patch_olla_nr.py (DL OLLA) applied first.
OFF by default: with UlOllaEnabled=false (the default) every result is unchanged.
usage (in ~/ns3/cl/ns-3.48):  python3 patch_ulolla_nr.py contrib/nr      then ./ns3 build

Why: in 5G-LENA the UL MCS comes only from the SINR of the vehicle's LAST uplink transmission (kept up to 1 s), with no
correction from HARQ feedback. Our vehicles send uplink at 10 Hz, so that SINR is ~100 ms old at 5.9 GHz and vehicle
speed. Commercial gNBs run OLLA on the uplink as well as the downlink. Same algorithm and the SAME parameters as the DL
OLLA already in every arm (fixed before any run, not tuned):
  per UE an offset D_ul (MCS steps) is subtracted from the SINR-derived UL MCS.
  On the HARQ result of every FIRST uplink transmission (rv = 0):  NACK -> D_ul += OllaStepUp;
  ACK -> D_ul -= OllaStepUp * T / (1 - T), T = OllaTargetBler (0.1). D_ul kept in [OllaMinOffset, OllaMaxOffset].
New attribute of ns3::NrMacSchedulerNs3: UlOllaEnabled (false).
Hook (unset = no effect): NrMacSchedulerNs3::s_ulOllaLog(cellId, rnti, ack, D_ul)   after every update (logging only).
Writes .bak_ulolla copies first; refuses to run twice."""
import os, shutil, sys
d = os.path.join(sys.argv[1], 'model') if len(sys.argv) > 1 else 'contrib/nr/model'

def patch(name, reps):
    p = os.path.join(d, name); s = open(p).read()
    if 'patch_ulolla_nr' in s: sys.exit(f'{p}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{p}: anchor not found exactly once ({s.count(old)}):\n{old[:120]}\n(apply patch_olla_nr.py first, or send me the file)')
        s = s.replace(old, new)
    shutil.copy(p, p + '.bak_ulolla'); open(p, 'w').write(s); print('patched', p)

patch('nr-mac-scheduler-ue-info.h', [
    ('    double m_ollaOffset{0.0}; //!< OLLA back-off in MCS steps, subtracted in GetDlMcs() (patch_olla_nr.py)\n',
     '    double m_ollaOffset{0.0}; //!< OLLA back-off in MCS steps, subtracted in GetDlMcs() (patch_olla_nr.py)\n'
     '    double m_ulOllaOffset{0.0}; //!< UL OLLA back-off in MCS steps (patch_ulolla_nr.py)\n'
     '    uint8_t m_ulMcsRaw{0};      //!< UL MCS from the last PUSCH SINR, before the UL OLLA offset (patch_ulolla_nr.py)\n'
     '    bool m_ulMcsRawSet{false};  //!< m_ulMcsRaw holds a SINR-derived value (patch_ulolla_nr.py)\n'),
])

patch('nr-mac-scheduler-cqi-management.cc', [
    ('#include "nr-amc.h"\n', '#include "nr-amc.h"\n\n#include <algorithm>\n#include <cmath>\n'),
    ('    ueInfo->m_ulCqi.m_wbCqi = GetAmcUl()->CreateCqiFeedbackSiso(specVals, ueInfo->m_ulMcs);\n',
     '    ueInfo->m_ulCqi.m_wbCqi = GetAmcUl()->CreateCqiFeedbackSiso(specVals, ueInfo->m_ulMcs);\n'
     '    ueInfo->m_ulMcsRaw = ueInfo->m_ulMcs; // patch_ulolla_nr.py\n'
     '    ueInfo->m_ulMcsRawSet = true;\n'
     '    if (ueInfo->m_ulOllaOffset != 0.0) // UL OLLA off or neutral: unchanged\n    {\n'
     '        const long hi = static_cast<long>(GetAmcUl()->GetMaxMcs());\n'
     '        const long m = static_cast<long>(ueInfo->m_ulMcsRaw) - std::lround(ueInfo->m_ulOllaOffset);\n'
     '        ueInfo->m_ulMcs = static_cast<uint8_t>(std::clamp(m, 0L, hi));\n    }\n'),
    ('            ue->m_ulMcs = GetStartMcsUl();\n',
     '            ue->m_ulMcs = GetStartMcsUl();\n            ue->m_ulMcsRawSet = false; // patch_ulolla_nr.py: no fresh SINR\n'),
])

patch('nr-mac-scheduler-ns3.h', [
    ('    static std::function<void(uint16_t cellId, uint16_t rnti, bool ack, double offset, double target)> s_ollaLog;\n',
     '    static std::function<void(uint16_t cellId, uint16_t rnti, bool ack, double offset, double target)> s_ollaLog;\n'
     '    /// UL OLLA (patch_ulolla_nr.py): called after every update (ack, new UL offset in MCS steps)\n'
     '    static std::function<void(uint16_t cellId, uint16_t rnti, bool ack, double offset)> s_ulOllaLog;\n'),
    ('    void OllaUpdate(uint16_t rnti, bool ack) const;\n',
     '    void OllaUpdate(uint16_t rnti, bool ack) const;\n'
     '    bool m_ulOllaEnabled{false};  //!< UL OLLA on/off (attribute UlOllaEnabled, patch_ulolla_nr.py)\n'
     '    void UlOllaUpdate(uint16_t rnti, bool ack) const;\n'),
])

patch('nr-mac-scheduler-ns3.cc', [
    ('            .AddAttribute("OllaTargetBler",\n',
     '            .AddAttribute("UlOllaEnabled",\n'
     '                          "Outer-loop link adaptation of the UL MCS from first-transmission HARQ results, same target, step and "\n'
     '                          "limits as the DL OLLA (patch_ulolla_nr.py)",\n'
     '                          BooleanValue(false),\n'
     '                          MakeBooleanAccessor(&NrMacSchedulerNs3::m_ulOllaEnabled),\n'
     '                          MakeBooleanChecker())\n'
     '            .AddAttribute("OllaTargetBler",\n'),
    ('template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks(',
     'std::function<void(uint16_t, uint16_t, bool, double)> NrMacSchedulerNs3::s_ulOllaLog; // patch_ulolla_nr.py\n\n'
     'void\nNrMacSchedulerNs3::UlOllaUpdate(uint16_t rnti, bool ack) const\n{\n'
     '    const auto it = m_ueMap.find(rnti);\n'
     '    if (it == m_ueMap.end())\n    {\n        return;\n    }\n'
     '    const double t = m_ollaTarget;\n'
     '    double& off = it->second->m_ulOllaOffset;\n'
     '    off += ack ? -m_ollaStep * t / (1.0 - t) : m_ollaStep;\n'
     '    off = std::clamp(off, m_ollaMin, m_ollaMax);\n'
     '    if (it->second->m_ulMcsRawSet) // apply now; otherwise at the next UL SINR report\n    {\n'
     '        const long hi = static_cast<long>(GetUlAmc()->GetMaxMcs());\n'
     '        const long m = static_cast<long>(it->second->m_ulMcsRaw) - std::lround(off);\n'
     '        it->second->m_ulMcs = static_cast<uint8_t>(std::clamp(m, 0L, hi));\n    }\n'
     '    if (s_ulOllaLog)\n    {\n        s_ulOllaLog(GetCellId(), rnti, ack, off);\n    }\n}\n\n'
     'template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks('),
    ('            OllaUpdate(rnti, harqFeedbackIt->IsReceivedOk()); // first transmissions only\n        }\n',
     '            OllaUpdate(rnti, harqFeedbackIt->IsReceivedOk()); // first transmissions only\n        }\n'
     '        if (m_ulOllaEnabled && direction == "UL" && ueProcess.m_dciElement->m_rv == 0)\n        {\n'
     '            UlOllaUpdate(rnti, harqFeedbackIt->IsReceivedOk()); // patch_ulolla_nr.py, first transmissions only\n        }\n'),
])
print('done - now: ./ns3 build')
