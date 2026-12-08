#!/usr/bin/env python3
"""Step B1, library side: outer-loop link adaptation (OLLA) for the downlink in 5G-LENA. OFF by default: with
OllaEnabled=false (the default) every result is unchanged, so older programs (e.g. indore-nr-prephase) behave as before.
usage (in ~/ns3/cl/ns-3.48, after patch_diag_nr.py):  python3 patch_olla_nr.py contrib/nr      then ./ns3 build

Standard OLLA (as in commercial gNBs; parameters fixed before any run, from the literature cited in the research report):
  per UE an offset D (in MCS steps) is subtracted from the CQI-derived DL MCS.
  On the HARQ feedback of every FIRST transmission (rv = 0) of a DL transport block:
      NACK -> D += OllaStepUp                    (1 MCS step)
      ACK  -> D -= OllaStepUp * T / (1 - T)      (T = target first-transmission BLER, default 0.1)
  D is kept in [OllaMinOffset, OllaMaxOffset] = [-10, +10]. A new cell (handover) starts from D = 0.
Attributes of ns3::NrMacSchedulerNs3: OllaEnabled (false), OllaTargetBler (0.1), OllaStepUp (1.0),
  OllaMinOffset (-10), OllaMaxOffset (10).
Hooks (unset = no effect):
  NrMacSchedulerNs3::s_ollaTarget(cellId, rnti) -> T for that UE (a value outside (0,1) = use OllaTargetBler)
  NrMacSchedulerNs3::s_ollaLog(cellId, rnti, ack, D, T)   after every update (logging)
Writes .bak_olla copies first; refuses to run twice."""
import os, shutil, sys
d = os.path.join(sys.argv[1], 'model') if len(sys.argv) > 1 else 'contrib/nr/model'

def patch(name, reps):
    p = os.path.join(d, name); s = open(p).read()
    if 'patch_olla_nr' in s: sys.exit(f'{p}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{p}: anchor not found exactly once ({s.count(old)}):\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(p, p + '.bak_olla'); open(p, 'w').write(s); print('patched', p)

patch('nr-mac-scheduler-ue-info.h', [
    ('    uint8_t GetDlMcs() const;\n',
     '    uint8_t GetDlMcs() const;\n'
     '    /// DL MCS before the outer-loop link adaptation offset (patch_olla_nr.py)\n'
     '    uint8_t GetDlMcsNoOlla() const;\n'),
    ('    uint8_t m_dlMcs{0}; //!< DL MCS\n',
     '    uint8_t m_dlMcs{0}; //!< DL MCS\n'
     '    double m_ollaOffset{0.0}; //!< OLLA back-off in MCS steps, subtracted in GetDlMcs() (patch_olla_nr.py)\n'),
])

patch('nr-mac-scheduler-ue-info.cc', [
    ('#include <numeric>\n', '#include <algorithm>\n#include <cmath>\n#include <numeric>\n'),
    ('uint8_t\nNrMacSchedulerUeInfo::GetDlMcs() const\n{\n',
     'uint8_t\nNrMacSchedulerUeInfo::GetDlMcs() const\n{\n'
     '    const uint8_t raw = GetDlMcsNoOlla();\n'
     '    if (m_ollaOffset == 0.0)\n    {\n        return raw; // OLLA off or neutral: unchanged\n    }\n'
     '    const long hi = m_dlAmc ? static_cast<long>(m_dlAmc->GetMaxMcs()) : 28L;\n'
     '    const long m = static_cast<long>(raw) - std::lround(m_ollaOffset);\n'
     '    return static_cast<uint8_t>(std::clamp(m, 0L, hi));\n}\n\n'
     'uint8_t\nNrMacSchedulerUeInfo::GetDlMcsNoOlla() const\n{\n'),
])

patch('nr-mac-scheduler-ns3.h', [
    ('    NrMacSchedulerNs3();\n',
     '    NrMacSchedulerNs3();\n\n'
     '    /// OLLA (patch_olla_nr.py): per-UE target first-transmission BLER; a value outside (0,1) = OllaTargetBler\n'
     '    static std::function<double(uint16_t cellId, uint16_t rnti)> s_ollaTarget;\n'
     '    /// OLLA (patch_olla_nr.py): called after every update (ack, new offset in MCS steps, target used)\n'
     '    static std::function<void(uint16_t cellId, uint16_t rnti, bool ack, double offset, double target)> s_ollaLog;\n'),
    ('    bool m_enableHarqReTx{true}; //!< Flag to enable or disable HARQ ReTx (attribute)\n',
     '    bool m_enableHarqReTx{true}; //!< Flag to enable or disable HARQ ReTx (attribute)\n'
     '    bool m_ollaEnabled{false};    //!< OLLA on/off (attribute OllaEnabled, patch_olla_nr.py)\n'
     '    double m_ollaTarget{0.1};     //!< default target first-transmission BLER (attribute)\n'
     '    double m_ollaStep{1.0};       //!< offset increase per NACK, MCS steps (attribute)\n'
     '    double m_ollaMin{-10.0};      //!< lowest offset (attribute)\n'
     '    double m_ollaMax{10.0};       //!< highest offset (attribute)\n'
     '    void OllaUpdate(uint16_t rnti, bool ack) const;\n'),
])

patch('nr-mac-scheduler-ns3.cc', [
    ('#include "ns3/boolean.h"\n', '#include "ns3/boolean.h"\n#include "ns3/double.h"\n'),
    ('            .AddAttribute("EnableHarqReTx",\n',
     '            .AddAttribute("OllaEnabled",\n'
     '                          "Outer-loop link adaptation of the DL MCS from first-transmission HARQ feedback (patch_olla_nr.py)",\n'
     '                          BooleanValue(false),\n'
     '                          MakeBooleanAccessor(&NrMacSchedulerNs3::m_ollaEnabled),\n'
     '                          MakeBooleanChecker())\n'
     '            .AddAttribute("OllaTargetBler",\n'
     '                          "OLLA target first-transmission BLER",\n'
     '                          DoubleValue(0.1),\n'
     '                          MakeDoubleAccessor(&NrMacSchedulerNs3::m_ollaTarget),\n'
     '                          MakeDoubleChecker<double>(1e-6, 0.5))\n'
     '            .AddAttribute("OllaStepUp",\n'
     '                          "OLLA offset increase per NACK, in MCS steps",\n'
     '                          DoubleValue(1.0),\n'
     '                          MakeDoubleAccessor(&NrMacSchedulerNs3::m_ollaStep),\n'
     '                          MakeDoubleChecker<double>(0.0))\n'
     '            .AddAttribute("OllaMinOffset",\n'
     '                          "OLLA lowest offset (MCS steps; negative = above the CQI-derived MCS)",\n'
     '                          DoubleValue(-10.0),\n'
     '                          MakeDoubleAccessor(&NrMacSchedulerNs3::m_ollaMin),\n'
     '                          MakeDoubleChecker<double>())\n'
     '            .AddAttribute("OllaMaxOffset",\n'
     '                          "OLLA highest offset (MCS steps)",\n'
     '                          DoubleValue(10.0),\n'
     '                          MakeDoubleAccessor(&NrMacSchedulerNs3::m_ollaMax),\n'
     '                          MakeDoubleChecker<double>())\n'
     '            .AddAttribute("EnableHarqReTx",\n'),
    ('template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks(',
     'std::function<double(uint16_t, uint16_t)> NrMacSchedulerNs3::s_ollaTarget; // patch_olla_nr.py\n'
     'std::function<void(uint16_t, uint16_t, bool, double, double)> NrMacSchedulerNs3::s_ollaLog;\n\n'
     'void\nNrMacSchedulerNs3::OllaUpdate(uint16_t rnti, bool ack) const\n{\n'
     '    const auto it = m_ueMap.find(rnti);\n'
     '    if (it == m_ueMap.end())\n    {\n        return;\n    }\n'
     '    double t = m_ollaTarget;\n'
     '    if (s_ollaTarget)\n    {\n        const double x = s_ollaTarget(GetCellId(), rnti);\n'
     '        if (x > 0.0 && x < 1.0)\n        {\n            t = x;\n        }\n    }\n'
     '    double& off = it->second->m_ollaOffset;\n'
     '    off += ack ? -m_ollaStep * t / (1.0 - t) : m_ollaStep;\n'
     '    off = std::clamp(off, m_ollaMin, m_ollaMax);\n'
     '    if (s_ollaLog)\n    {\n        s_ollaLog(GetCellId(), rnti, ack, off, t);\n    }\n}\n\n'
     'template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks('),
    ('        // RV number should not be greater than 3\n        NS_ASSERT(ueProcess.m_dciElement->m_rv < 4);\n',
     '        // RV number should not be greater than 3\n        NS_ASSERT(ueProcess.m_dciElement->m_rv < 4);\n'
     '        if (m_ollaEnabled && direction == "DL" && ueProcess.m_dciElement->m_rv == 0)\n        {\n'
     '            OllaUpdate(rnti, harqFeedbackIt->IsReceivedOk()); // first transmissions only\n        }\n'),
])
print('done - now: ./ns3 build')
