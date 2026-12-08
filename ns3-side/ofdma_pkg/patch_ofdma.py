#!/usr/bin/env python3
"""OFDMA scheduler option (realism: real gNBs share each symbol across vehicles in frequency). Scenario only.
Apply after cio_pkg/patch_cio.py.   usage:  python3 ofdma_pkg/patch_ofdma.py scratch/indore-nr-12cell.cc   then ./ns3 build
  --ofdma=1   scheduler = 5G-LENA NrMacSchedulerOfdmaQos (same QoS priorities as TdmaQos), wrapped in OodaOfdmaScheduler, which only
              keeps our per-site load measurement (queues, head-of-line delay, symbol use: load_5s, rule_5s, req_KKKK_load.csv).
              Byte split between a vehicle's flows: 5G-LENA's round robin (NrMacSchedulerLcRR).
              Not available with --ofdma=1: the TDMA-only arms (--urllcFirst, --harqOldest, --ufAll, --qRule); --prbSplit files are ignored.
  default (--ofdma=0): unchanged (TDMA), checked by a 10 s run before/after.
Writes .bak_ofdma first; refuses to run twice."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_ofdma' in s: sys.exit('already patched')
if 'g_cioCtrl' not in s: sys.exit('apply cio_pkg/patch_cio.py first')

CLS = r'''/* ---------------------------------------------------------------- OFDMA scheduler option (patch_ofdma.py) */
static bool g_ofdma = false; // --ofdma=1

class OodaOfdmaScheduler : public NrMacSchedulerOfdmaQos
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid =
            TypeId("ns3::OodaOfdmaScheduler").SetParent<NrMacSchedulerOfdmaQos>().AddConstructor<OodaOfdmaScheduler>();
        return tid;
    }

  protected:
    BeamSymbolMap AssignDLRBG(uint32_t symAvail, const ActiveUeMap& activeDl) const override
    {
        const uint32_t b2Site = SiteOfCell(GetCellId());
        if (g_olla) // the same load accounting as OodaSplitScheduler (read-only)
        {
            B2Acc& a = g_b2Acc[b2Site];
            a.slots += 1;
            g_qrTick[b2Site].slots += 1;
            a.symAvail += symAvail;
            for (const auto& b : activeDl)
            {
                for (const auto& u : b.second)
                {
                    for (const auto& lcg : u.first->m_dlLCG)
                    {
                        for (const auto lcId : lcg.second->GetLCId())
                        {
                            const double x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);
                            const bool embb = lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI;
                            (embb ? a.be : a.bu) += x;
                            QrTick& q = g_qrTick[b2Site];
                            if (embb)
                            {
                                q.be += x;
                            }
                            else if (x > 0.0)
                            {
                                q.hol = std::max(q.hol, static_cast<double>(lcg.second->GetLC(lcId)->m_rlcTransmissionQueueHolDelay));
                            }
                        }
                    }
                }
            }
        }
        BeamSymbolMap r = NrMacSchedulerOfdmaQos::AssignDLRBG(symAvail, activeDl);
        if (g_olla)
        {
            for (const auto& x : r)
            {
                g_b2Acc[b2Site].symUsed += x.second;
            }
        }
        return r;
    }
};

'''

reps = [
    ('static void\nLoadFastModel(const std::string& path)\n', CLS + 'static void\nLoadFastModel(const std::string& path)\n'),
    ('    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());\n',
     '    if (g_ofdma) // patch_ofdma.py\n    {\n'
     '        if (!prioSched)\n        {\n            NS_FATAL_ERROR("--ofdma=1 needs --prioSched=1 (QoS scheduler)");\n        }\n'
     '        if (g_ufAll || g_qRule || g_b2UrllcFirst || g_b2HarqOldest)\n        {\n'
     '            NS_FATAL_ERROR("--urllcFirst/--harqOldest/--ufAll/--qRule are TDMA-only: not with --ofdma=1");\n        }\n'
     '        nrHelper->SetSchedulerTypeId(OodaOfdmaScheduler::GetTypeId()); // [NR-API]\n'
     '        Config::SetDefault("ns3::NrMacSchedulerNs3::SchedLcAlgorithmType", TypeIdValue(NrMacSchedulerLcRR::GetTypeId())); // [NR-API]\n'
     '        std::cout << "scheduler: OFDMA QoS (OodaOfdmaScheduler)" << std::endl;\n    }\n'
     '    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());\n'),
    ('    cmd.AddValue("diag",',
     '    cmd.AddValue("ofdma", "1 = OFDMA QoS scheduler instead of TDMA QoS (patch_ofdma.py; needs --prioSched=1)", g_ofdma);\n'
     '    cmd.AddValue("diag",'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_ofdma'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
