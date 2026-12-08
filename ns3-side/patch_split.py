#!/usr/bin/env python3
"""Per-class resource split (Decide's prb_priority) for indore-nr-12cell.cc
(apply AFTER patch_ctrl_loop.py, patch_ctrl_live.py, patch_prio.py and patch_mc.py).
usage:  python3 patch_split.py scratch/indore-nr-12cell.cc      (writes .bak_split first)   then ./ns3 build

--prbSplit=1 (needs --prioSched=1 and --multiClass=1):
  * every vehicle gets one more dedicated QoS flow for its eMBB downlink (UE port 10000+i -> 5QI 8, non-GBR), so URLLC and
    eMBB downlink data sit in separate logical channels at the gNB (URLLC = default flow + the 5QI-75 priority flow)
  * the gNB scheduler becomes OodaSplitScheduler = NrMacSchedulerTdmaQos plus a per-cell downlink class split:
      in a cell listed in prb_KKKK.csv ('site,urllc_pct,embb_pct,mmtc_pct,first', written by the controller before resp_k),
      every downlink slot is filled in three passes:
        1. the first class in the policy's priority order (urllc or embb) may use up to its share of the slot's symbols,
           share = its pct / (urllc_pct + embb_pct)   (mMTC has no downlink traffic in this scenario)
        2. the other class gets the remaining symbols
        3. symbols still free go to any vehicle with data left (work-conserving: an unused share is not wasted)
      the bytes of each vehicle's transport block are then given to its logical channels in the same order (first class up
      to what pass 1 granted it, then the other class, then any leftover), round robin inside a class
    a cell with no entry (no valid policy yet, or a controller that writes no prb files) is scheduled exactly as with
    NrMacSchedulerTdmaQos and round-robin byte distribution (the 5G-LENA defaults)
  * the uplink is not split (uplink logical channels are filled by the vehicle)
  * <outPrefix>_prb_5s.csv: per window and site, the shares in force and the downlink bytes actually given to each class
Without --prbSplit the scenario is exactly as before. Compare --prbSplit=1 runs only with other --prbSplit=1 runs
(the extra eMBB flow changes the QoS scheduler's weights)."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'OodaSplitScheduler' in s: sys.exit('already patched')
if 'g_mc' not in s or 'OodaSender' not in s: sys.exit('apply patch_prio.py and patch_mc.py first')

CLASSES = r'''
/* ---------------------------------------------------------------- per-class downlink scheduler (patch_split.py) */
static uint32_t
SiteOfCell(uint16_t cell)
{
    const auto it = g_ctx.cellToSite.find(cell);
    return it == g_ctx.cellToSite.end() ? 999 : it->second;
}

class OodaSplitLc : public NrMacSchedulerLcAlgorithm
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::OodaSplitLc").SetParent<NrMacSchedulerLcAlgorithm>().AddConstructor<OodaSplitLc>();
        return tid;
    }

  private:
    using LcMap = std::map<std::pair<Lcg, LcId>, std::pair<UnassignedBytes, AssignedBytes>>;

    static LcMap DataLcs(const std::unordered_map<uint8_t, LCGPtr>& ueLCG, bool isDl)
    {
        LcMap m = RetrieveActiveLcs(ueLCG, isDl);
        for (auto it = m.begin(); it != m.end();) // SRB0/SRB1 are served before (AssignControlBytes), as in NrMacSchedulerLcRR
        {
            it = (it->first.second == 0 || it->first.second == 1) ? m.erase(it) : std::next(it);
        }
        return m;
    }

    // round robin over the LCs of m with at most 'avail' bytes; same rules as NrMacSchedulerLcRR; returns the bytes used
    static uint32_t Fill(LcMap& m, uint32_t avail)
    {
        constexpr uint32_t kMin = 3 + 7;
        uint32_t tbs = avail;
        while (tbs >= kMin)
        {
            const auto numActive = std::count_if(m.begin(), m.end(), [](const auto& x) { return x.second.first > 0; });
            const auto numServable = std::min<std::size_t>(static_cast<std::size_t>(numActive), tbs / kMin);
            if (numServable == 0)
            {
                break;
            }
            uint32_t block = tbs / static_cast<uint32_t>(numServable);
            for (const auto& x : m)
            {
                if (x.second.first > 0)
                {
                    block = std::min(block, x.second.first);
                }
            }
            block = std::max(block, kMin);
            for (auto& x : m)
            {
                if (x.second.first == 0)
                {
                    continue;
                }
                if (tbs < kMin)
                {
                    break;
                }
                const uint32_t a = std::min(block, tbs);
                x.second.second += a;
                tbs -= a;
                x.second.first = x.second.first >= a ? x.second.first - a : 0u;
                if (tbs == 0)
                {
                    break;
                }
            }
        }
        return avail - tbs;
    }

    static void Emit(const LcMap& m, std::vector<Assignation>& ret)
    {
        for (const auto& x : m)
        {
            if (x.second.second > 0)
            {
                ret.emplace_back(x.first.first, x.first.second, x.second.second);
            }
        }
    }

    std::vector<Assignation> DoAssignBytesToDlLC(const std::unordered_map<uint8_t, LCGPtr>& ueLCG,
                                                 uint32_t tbs,
                                                 Time slotPeriod) const override
    {
        std::vector<Assignation> ret;
        LcMap all = DataLcs(ueLCG, true);
        if (all.empty())
        {
            return ret;
        }
        const uint32_t site = SiteOfCell(g_prbCurCell);
        bool split = false, embbFirst = false;
        uint32_t g1 = 0;
        const auto gc = g_prbFirstGrant.find(g_prbCurCell);
        if (gc != g_prbFirstGrant.end())
        {
            const auto r = gc->second.find(g_prbCurRnti);
            const auto sh = g_prb.find(site);
            if (r != gc->second.end() && sh != g_prb.end())
            {
                split = true;
                g1 = r->second;
                embbFirst = sh->second.embbFirst;
            }
        }
        LcMap first, second;
        for (const auto& x : all)
        {
            const bool embb = ueLCG.at(x.first.first)->GetLC(x.first.second)->m_fiveQi == OODA_EMBB_5QI;
            (embb == embbFirst ? first : second).insert(x);
        }
        if (split)
        {
            tbs -= Fill(first, std::min(tbs, g1)); // 1. first class: what pass 1 granted it
            tbs -= Fill(second, tbs);              // 2. the other class
            tbs -= Fill(first, tbs);               // 3. leftover
            Emit(first, ret);
            Emit(second, ret);
        }
        else
        {
            Fill(all, tbs); // no split in this cell: plain round robin (= NrMacSchedulerLcRR)
            Emit(all, ret);
            first.clear();
            second.clear();
            for (const auto& x : all)
            {
                const bool embb = ueLCG.at(x.first.first)->GetLC(x.first.second)->m_fiveQi == OODA_EMBB_5QI;
                (embb ? second : first).insert(x); // for the byte log only: first = urllc, second = embb
            }
            embbFirst = false;
        }
        double bu = 0, be = 0;
        for (const auto& x : first)
        {
            (embbFirst ? be : bu) += x.second.second;
        }
        for (const auto& x : second)
        {
            (embbFirst ? bu : be) += x.second.second;
        }
        auto& acc = g_prbBytes[site];
        acc[0] += bu;
        acc[1] += be;
        (void)slotPeriod;
        return ret;
    }

    std::vector<Assignation> DoAssignBytesToUlLC(const std::unordered_map<uint8_t, LCGPtr>& ueLCG, uint32_t tbs) const override
    {
        std::vector<Assignation> ret;
        LcMap all = DataLcs(ueLCG, false);
        Fill(all, tbs); // uplink: plain round robin (= NrMacSchedulerLcRR)
        Emit(all, ret);
        return ret;
    }
};

class OodaSplitScheduler : public NrMacSchedulerTdmaQos
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid =
            TypeId("ns3::OodaSplitScheduler").SetParent<NrMacSchedulerTdmaQos>().AddConstructor<OodaSplitScheduler>();
        return tid;
    }

  protected:
    BeamSymbolMap AssignDLRBG(uint32_t symAvail, const ActiveUeMap& activeDl) const override
    {
        const uint16_t cell = GetCellId();
        auto& grant = g_prbFirstGrant[cell];
        grant.clear();
        const auto sh = g_prb.find(SiteOfCell(cell));
        if (sh == g_prb.end() || sh->second.urllc + sh->second.embb <= 0.0 || symAvail == 0)
        {
            return NrMacSchedulerTdmaQos::AssignDLRBG(symAvail, activeDl); // no split in this cell
        }
        const bool embbFirst = sh->second.embbFirst;
        const double fShare = (embbFirst ? sh->second.embb : sh->second.urllc) / (sh->second.urllc + sh->second.embb);
        const std::vector<bool> mask = GetDlBitmask();
        const uint32_t nRbg = std::max<uint32_t>(1, static_cast<uint32_t>(std::count(mask.begin(), mask.end(), true)));
        auto usedSym = [&]() {
            uint32_t n = 0;
            for (const auto& b : activeDl)
            {
                for (const auto& u : b.second)
                {
                    n += u.first->m_dlRBG.size() / nRbg;
                }
            }
            return n;
        };
        ActiveUeMap p1, p2;
        std::map<uint16_t, uint32_t> secondBytes;
        for (const auto& b : activeDl)
        {
            for (const auto& u : b.second)
            {
                uint32_t bu = 0, be = 0;
                for (const auto& lcg : u.first->m_dlLCG)
                {
                    for (const auto lcId : lcg.second->GetLCId())
                    {
                        const uint32_t x = lcg.second->GetTotalSizeOfLCPlusOverheads(lcId, true);
                        (lcg.second->GetLC(lcId)->m_fiveQi == OODA_EMBB_5QI ? be : bu) += x;
                    }
                }
                const uint32_t f = embbFirst ? be : bu;
                secondBytes[u.first->m_rnti] = embbFirst ? bu : be;
                if (f > 0)
                {
                    p1[b.first].emplace_back(u.first, f);
                }
            }
        }
        const uint32_t sym1 = std::min<uint32_t>(symAvail, static_cast<uint32_t>(std::lround(fShare * symAvail)));
        if (sym1 > 0 && !p1.empty())
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(sym1, p1); // 1. first class, up to its share
        }
        for (const auto& b : activeDl)
        {
            for (const auto& u : b.second)
            {
                const uint32_t have = u.first->m_dlRBG.empty() ? 0 : u.first->m_dlTbSize;
                grant[u.first->m_rnti] = have;
                const uint32_t sb = secondBytes[u.first->m_rnti];
                if (sb > 0)
                {
                    p2[b.first].emplace_back(u.first, have + sb);
                }
            }
        }
        uint32_t used = usedSym();
        if (used < symAvail && !p2.empty())
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(symAvail - used, p2); // 2. the other class
        }
        used = usedSym();
        if (used < symAvail)
        {
            NrMacSchedulerTdmaQos::AssignDLRBG(symAvail - used, activeDl); // 3. work-conserving leftover
        }
        BeamSymbolMap ret;
        for (const auto& b : activeDl)
        {
            uint32_t n = 0;
            for (const auto& u : b.second)
            {
                n += u.first->m_dlRBG.size() / nRbg;
            }
            ret[b.first] = n;
        }
        return ret;
    }

    std::shared_ptr<DciInfoElementTdma> CreateDlDci(PointInFTPlane* spoint,
                                                    const std::shared_ptr<NrMacSchedulerUeInfo>& ueInfo,
                                                    uint32_t maxSym) const override
    {
        g_prbCurCell = GetCellId(); // the byte distribution that follows this DCI belongs to this vehicle
        g_prbCurRnti = ueInfo->m_rnti;
        return NrMacSchedulerTdmaQos::CreateDlDci(spoint, ueInfo, maxSym);
    }
};

'''

GLOBALS = r'''static double g_ueDefault = 23.0;

/* ---------------------------------------------------------------- per-class downlink resource split (patch_split.py) */
struct OodaPrb
{
    double urllc = 0.0, embb = 0.0, mmtc = 0.0;
    bool embbFirst = false;
};
static bool g_prbOn = false;                                              // --prbSplit=1
static std::map<uint32_t, OodaPrb> g_prb;                                 // site -> shares in force (prb_KKKK.csv)
static std::map<uint16_t, std::map<uint16_t, uint32_t>> g_prbFirstGrant; // cellId -> rnti -> bytes pass 1 gave the first class
static uint16_t g_prbCurCell = 0, g_prbCurRnti = 0;                       // the vehicle whose DCI was just created
static std::map<uint32_t, std::array<double, 2>> g_prbBytes;             // site -> downlink bytes given to {urllc, embb} (window)
static std::ofstream g_prbLog;
static const uint8_t OODA_EMBB_5QI = 8; // NGBR_VIDEO_TCP_PREMIUM: the eMBB flow; every other data flow is URLLC
'''

READ = r'''            if (g_prbOn)
            {
                char rb[64];
                std::snprintf(rb, sizeof(rb), "prb_%04u.csv", k);
                std::ifstream rin(CtrlPath(rb)); // written by the controller before resp_k; missing = keep
                std::string rl;
                std::getline(rin, rl); // header
                while (std::getline(rin, rl))
                {
                    if (!rl.empty() && rl.back() == '\r')
                    {
                        rl.pop_back();
                    }
                    std::stringstream ss(rl);
                    std::string f[5];
                    for (int j = 0; j < 5 && std::getline(ss, f[j], ','); ++j)
                    {
                    }
                    if (!f[0].empty() && !f[2].empty())
                    {
                        OodaPrb x;
                        x.urllc = std::stod(f[1]);
                        x.embb = std::stod(f[2]);
                        x.mmtc = f[3].empty() ? 0.0 : std::stod(f[3]);
                        x.embbFirst = f[4] == "embb";
                        g_prb[(uint32_t)std::stoul(f[0])] = x;
                    }
                }
            }
            if (g_uePowOn)
            {
                char ub[64];'''

LOG = r'''    if (g_prbOn)
    {
        for (uint32_t st = 0; st < N_SITES; ++st)
        {
            const auto sh = g_prb.find(st);
            const auto by = g_prbBytes.find(st);
            const double bu = by == g_prbBytes.end() ? 0.0 : by->second[0], be = by == g_prbBytes.end() ? 0.0 : by->second[1];
            g_prbLog << ws + g_tOffset << "," << we + g_tOffset << "," << st << ","
                     << (sh == g_prb.end() ? 1 : 0) << "," << (sh == g_prb.end() ? 0.0 : sh->second.urllc) << ","
                     << (sh == g_prb.end() ? 0.0 : sh->second.embb) << "," << (sh == g_prb.end() ? 0.0 : sh->second.mmtc) << ","
                     << (sh != g_prb.end() && sh->second.embbFirst ? "embb" : "urllc") << "," << bu << "," << be << ","
                     << (bu + be > 0 ? be / (bu + be) : 0.0) << "\n";
        }
        g_prbLog.flush();
        g_prbBytes.clear();
    }
    std::ostringstream ueReq; // per-vehicle lines for the controller
'''

reps = [
    ('#include "ns3/point-to-point-module.h"\n',
     '#include "ns3/point-to-point-module.h"\n#include "ns3/nr-mac-scheduler-tdma-qos.h"\n#include "ns3/nr-mac-scheduler-lc-alg.h"\n'
     '#include "ns3/nr-mac-scheduler-lcg.h"\n#include "ns3/nr-mac-scheduler-ue-info.h"\n'),
    ('#include <map>\n', '#include <map>\n#include <unordered_map>\n'),
    ('static double g_ueDefault = 23.0;\n', GLOBALS),
    ('''    return it == g_ctx.cellToSite.end() ? 999 : it->second;
}
''', '''    return it == g_ctx.cellToSite.end() ? 999 : it->second;
}
''' + CLASSES),
    ('            if (g_uePowOn)\n            {\n                char ub[64];', READ),
    ('    std::ostringstream ueReq; // per-vehicle lines for the controller\n', LOG),
    ('    bool multiClass = false, uePowCtrl = false;\n', '    bool multiClass = false, uePowCtrl = false, prbSplit = false;\n'),
    ('    cmd.AddValue("uePowCtrl",',
     '    cmd.AddValue("prbSplit", "1 = per-class downlink resource split per cell from prb_KKKK.csv (needs prioSched=1, multiClass=1)", prbSplit);\n'
     '    cmd.AddValue("uePowCtrl",'),
    ('    g_uePowOn = uePowCtrl;\n',
     '    g_uePowOn = uePowCtrl;\n'
     '    if (prbSplit && (!prioSched || !multiClass))\n    {\n        NS_FATAL_ERROR("--prbSplit=1 needs --prioSched=1 and --multiClass=1");\n    }\n'
     '    g_prbOn = prbSplit;\n'),
    ('    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());\n',
     '''    if (prbSplit)
    {
        nrHelper->SetSchedulerTypeId(OodaSplitScheduler::GetTypeId());                                    // TdmaQos + class split
        Config::SetDefault("ns3::NrMacSchedulerNs3::SchedLcAlgorithmType", TypeIdValue(OodaSplitLc::GetTypeId())); // [NR-API]
        nrHelper->SetGnbBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_PREMIUM", UintegerValue(0)); // [NR-API]
        nrHelper->SetUeBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_PREMIUM", UintegerValue(0));  // [NR-API]
    }
    NetDeviceContainer gnbDevs = nrHelper->InstallGnbDevice(gnbNodes, band.GetBwps());
'''),
    ('''            nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), flow, rule); // [NR-API]
        }
''', '''            nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), flow, rule); // [NR-API]
            if (prbSplit)
            {
                Ptr<NrQosRule> er = Create<NrQosRule>();
                NrQosRule::PacketFilter ef;
                ef.direction = NrQosRule::DOWNLINK;
                ef.localPortStart = static_cast<uint16_t>(10000 + i); // the vehicle's eMBB downlink port
                ef.localPortEnd = static_cast<uint16_t>(10000 + i);
                er->Add(ef);
                NrQosFlow eflow(NrQosFlow::NGBR_VIDEO_TCP_PREMIUM);
                nrHelper->ActivateDedicatedQosFlow(ueDevs.Get(i), eflow, er); // [NR-API]
            }
        }
        if (prbSplit)
        {
            std::cout << "class split ON: eMBB downlink -> 5QI 8 flow per vehicle; OodaSplitScheduler, shares from prb_KKKK.csv\\n";
        }
'''),
    ('    g_ctx.cell.open(outPrefix + "_cells_5s.csv");\n',
     '''    g_ctx.cell.open(outPrefix + "_cells_5s.csv");
    if (g_prbOn)
    {
        g_prbLog.open(outPrefix + "_prb_5s.csv");
        g_prbLog << std::fixed << std::setprecision(4)
                 << "window_start,window_end,site,no_split,urllc_pct,embb_pct,mmtc_pct,first,dl_bytes_urllc,dl_bytes_embb,embb_byte_frac\\n";
    }
'''),
    ('    g_ctx.cell.close();\n', '    g_ctx.cell.close();\n    if (g_prbOn)\n    {\n        g_prbLog.close();\n    }\n'),
    ('(g_uePowOn ? ", vehicle-power sites " + std::to_string(g_uePow.size()) : std::string())',
     '(g_uePowOn ? ", vehicle-power sites " + std::to_string(g_uePow.size()) : std::string()) << (g_prbOn ? ", split sites " + std::to_string(g_prb.size()) : std::string())'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_split'); open(p, 'w').write(s)
print('patched', p, '- now: ./ns3 build')
