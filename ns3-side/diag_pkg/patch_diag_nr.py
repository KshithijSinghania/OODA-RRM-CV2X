#!/usr/bin/env python3
"""Loss diagnostics, library side (step A). Adds two read-only hooks to 5G-LENA; nothing is changed while they are unset,
and the scenario sets them only with --diag=1.
usage (in ~/ns3/cl/ns-3.48):  python3 patch_diag_nr.py contrib/nr      then ./ns3 build
  NrRlc::s_diagDrop(packet, reason)   every RLC UM SDU lost at the transmitter:
        0 = transmit buffer full (MaxTxBufferSize), 1 = discard timer (head-of-line delay above the flow's delay budget),
        2 = still in the transmit buffer when the RLC entity was disposed (handover / release: not forwarded)
  NrMacSchedulerNs3::s_diagHarq(cellId, rnti, tbBytes, dl, kind)   a HARQ process given up:
        kind 0 = NACK after the last retransmission, 1 = process timer expired without feedback
Writes .bak_diag copies first; refuses to run twice."""
import os, shutil, sys
d = os.path.join(sys.argv[1], 'model') if len(sys.argv) > 1 else 'contrib/nr/model'

def patch(name, reps):
    p = os.path.join(d, name); s = open(p).read()
    if 's_diag' in s: sys.exit(f'{p}: already patched')
    for old, new in reps:
        if s.count(old) != 1: sys.exit(f'{p}: anchor not found exactly once ({s.count(old)}):\n{old[:120]}\n(send me the file)')
        s = s.replace(old, new)
    shutil.copy(p, p + '.bak_diag'); open(p, 'w').write(s); print('patched', p)

patch('nr-rlc.h', [
    ('#include <list>\n', '#include <functional>\n#include <list>\n'),
    ('    void SetRnti(uint16_t rnti);\n',
     '    void SetRnti(uint16_t rnti);\n\n'
     '    /// loss diagnostics (patch_diag_nr.py): every RLC SDU lost at the transmitter; reason 0 = buffer full,\n'
     '    /// 1 = discard timer, 2 = left in the transmit buffer when the entity was disposed. Unset = no effect.\n'
     '    static std::function<void(Ptr<const Packet>, uint8_t)> s_diagDrop;\n'),
])

patch('nr-rlc-um.cc', [
    ('NrRlcUm::~NrRlcUm()\n',
     'std::function<void(Ptr<const Packet>, uint8_t)> NrRlc::s_diagDrop; // patch_diag_nr.py\n\nNrRlcUm::~NrRlcUm()\n'),
    ('    NS_LOG_FUNCTION(this);\n    m_reorderingTimer.Cancel();\n    m_bsrTimer.Cancel();\n',
     '    NS_LOG_FUNCTION(this);\n'
     '    if (s_diagDrop)\n    {\n        for (const auto& e : m_txBuffer)\n        {\n            s_diagDrop(e.m_pdu, 2); // never transmitted\n        }\n    }\n'
     '    m_reorderingTimer.Cancel();\n    m_bsrTimer.Cancel();\n'),
    ('                m_txDropTrace(p);\n\n                // The packet has been discarded',
     '                if (s_diagDrop)\n                {\n                    s_diagDrop(p, 1);\n                }\n'
     '                m_txDropTrace(p);\n\n                // The packet has been discarded'),
    ('        NS_LOG_LOGIC("packet size     = " << p->GetSize());\n        m_txDropTrace(p);\n    }\n',
     '        NS_LOG_LOGIC("packet size     = " << p->GetSize());\n'
     '        if (s_diagDrop)\n        {\n            s_diagDrop(p, 0);\n        }\n'
     '        m_txDropTrace(p);\n    }\n'),
])

patch('nr-mac-scheduler-ns3.h', [
    ('    NrMacSchedulerNs3();\n',
     '    NrMacSchedulerNs3();\n\n'
     '    /// loss diagnostics (patch_diag_nr.py): a HARQ process given up; kind 0 = NACK after the last retransmission,\n'
     '    /// 1 = process timer expired. Unset = no effect.\n'
     '    static std::function<void(uint16_t cellId, uint16_t rnti, uint32_t tbBytes, bool dl, uint8_t kind)> s_diagHarq;\n'),
])

patch('nr-mac-scheduler-ns3.cc', [
    ('template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks(',
     'std::function<void(uint16_t, uint16_t, uint32_t, bool, uint8_t)> NrMacSchedulerNs3::s_diagHarq; // patch_diag_nr.py\n\n'
     'template <typename T>\nvoid\nNrMacSchedulerNs3::ProcessHARQFeedbacks('),
    ('        if (harqFeedbackIt->IsReceivedOk() || ueProcess.m_dciElement->m_rv == maxHarqReTx)\n        {\n',
     '        if (harqFeedbackIt->IsReceivedOk() || ueProcess.m_dciElement->m_rv == maxHarqReTx)\n        {\n'
     '            if (s_diagHarq && !harqFeedbackIt->IsReceivedOk())\n            {\n'
     '                s_diagHarq(GetCellId(), rnti, ueProcess.m_dciElement->m_tbSize, direction == "DL", 0);\n            }\n'),
    ('            harq->Erase(processId);\n',
     '            if (s_diagHarq)\n            {\n'
     '                const auto ue = m_ueMap.find(rnti);\n'
     '                const bool dl = ue != m_ueMap.end() && harq == &ue->second->m_dlHarq;\n'
     '                s_diagHarq(GetCellId(), rnti, process.m_dciElement ? process.m_dciElement->m_tbSize : 0, dl, 1);\n'
     '            }\n'
     '            harq->Erase(processId);\n'),
])
print('done - now: ./ns3 build')
