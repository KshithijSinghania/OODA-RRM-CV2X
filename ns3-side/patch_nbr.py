#!/usr/bin/env python3
"""Phase 2 calibration logging: every cell's RSRP as each vehicle measures it (serving AND neighbours), per window.
Apply AFTER patch_emerg.py.  usage:  python3 patch_nbr.py scratch/indore-nr-12cell.cc   then ./ns3 build
--nbrLog=1 writes <outPrefix>_nbr_5s.csv:
  vehicle_id,window_start,window_end,site,rsrp_dbm,n_reports,serving,cell_tx_dbm,warmup
  rsrp_dbm = mean (linear) of the vehicle's RSRP reports for that cell in the window (standard UE measurement reports,
  5G-LENA trace ReportUeMeasurements); cell_tx_dbm = that cell's transmit power at the end of the window. With both,
  path gain = rsrp - tx, so SINR and serving cell can be predicted for ANY power setting (calibration, Phase 2).
Without --nbrLog the scenario is exactly as before. Writes .bak_nbr first."""
import shutil, sys
p = sys.argv[1]; s = open(p).read()
if 'g_nbrOn' in s: sys.exit('already patched')
if 'g_emIds' not in s: sys.exit('apply patch_emerg.py first')
reps = [
 ('/* ------------------------------------------------------------- radio logging */\nstruct UeWin\n',
  '/* ------------------------------------------------------------- radio logging */\n'
  'static bool g_nbrOn = false;                                              // --nbrLog=1 (patch_nbr.py)\n'
  'static std::vector<std::map<uint16_t, std::pair<double, uint32_t>>> g_nbr; // per vehicle: cellId -> (sum mW, reports)\n'
  'static std::ofstream g_nbrLog;\n'
  'struct UeWin\n'),
 ('    // ReportUeMeasurements: RSRP in dBm, serving cell only\n',
  '    if (g_nbrOn && std::isfinite(rsrp) && idx < g_nbr.size())\n    {\n'
  '        auto& e = g_nbr[idx][cellId]; // every measured cell, serving or not\n'
  '        e.first += std::pow(10.0, rsrp / 10.0);\n        e.second++;\n    }\n'
  '    // ReportUeMeasurements: RSRP in dBm, serving cell only\n'),
 ('    std::ostringstream ueReq; // per-vehicle lines for the controller\n',
  '''    if (g_nbrOn)
    {
        for (uint32_t i = 0; i < g_nbr.size(); ++i)
        {
            const uint32_t sv = ServingSite(i);
            for (const auto& kv : g_nbr[i])
            {
                const auto st = g_ctx.cellToSite.find(kv.first);
                if (st == g_ctx.cellToSite.end() || kv.second.second == 0)
                {
                    continue;
                }
                g_nbrLog << g_ctx.ids[i] << "," << ws + g_tOffset << "," << we + g_tOffset << "," << st->second << ","
                         << 10.0 * std::log10(kv.second.first / kv.second.second) << "," << kv.second.second << ","
                         << (sv == st->second ? 1 : 0) << "," << (st->second < g_curTx.size() ? g_curTx[st->second] : 0.0) << ","
                         << (we <= g_warmup ? 1 : 0) << "\\n";
            }
            g_nbr[i].clear();
        }
        g_nbrLog.flush();
    }
    std::ostringstream ueReq; // per-vehicle lines for the controller
'''),
 ('    cmd.AddValue("radioTraces",',
  '    cmd.AddValue("nbrLog", "1 = log every cell\'s RSRP per vehicle per window (<outPrefix>_nbr_5s.csv)", g_nbrOn);\n    cmd.AddValue("radioTraces",'),
 ('    g_ueWin.assign(nUe, UeWin());\n',
  '    g_ueWin.assign(nUe, UeWin());\n    g_nbr.assign(nUe, {});\n'),
 ('    g_ctx.cell.open(outPrefix + "_cells_5s.csv");\n',
  '    g_ctx.cell.open(outPrefix + "_cells_5s.csv");\n'
  '    if (g_nbrOn)\n    {\n        g_nbrLog.open(outPrefix + "_nbr_5s.csv");\n'
  '        g_nbrLog << std::fixed << std::setprecision(3) << "vehicle_id,window_start,window_end,site,rsrp_dbm,n_reports,serving,cell_tx_dbm,warmup\\n";\n    }\n'),
]
for old, new in reps:
    if s.count(old) != 1: sys.exit(f'anchor not found exactly once ({s.count(old)}):\n{old[:110]}\n(send me the file)')
    s = s.replace(old, new)
shutil.copy(p, p + '.bak_nbr'); open(p, 'w').write(s); print('patched', p, '- now: ./ns3 build')
