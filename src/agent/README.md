# src/agent：固定規則對照組（A0）與任務定義

依分工由林柏岳負責。**草稿，待組員與老師確認。**

> ⚠️ 目前只接合成快照（`src/dt-api/build_snapshot.py`）。合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

## 內容

| 檔案 | 用途 |
|---|---|
| `rule_baseline.py` | A0 固定規則對照組。`decide()` 是純決策；`run_d1()`、`run_d4()` 負責呼叫 API |
| `tasks/d1.json` | D1 任務定義：查詢某區等級，只讀 |
| `tasks/d4.json` | D4 任務定義：判斷狀況並通知、開工單 |
| `test_rule_baseline.py` | 以 dt-api 參考伺服器＋checker 驗收對照組 |
| `test_cli_json_index.py` | `--json` 一致性（草稿）：9 個支援 `--json` 的 CLI 的 `--help` 都列出 `--json` 並標 opt-in 和草稿；README 索引表對應列有提到 `--json`；`--json` 一覽表的 schema 與程式常數相同；沒支援 `--json` 的 CLI 的 `--help` 不出現 `--json` |
| `test_cross_cli_json.py` | 跨 CLI `--json` 一致性整合驗收（草稿，待組員確認）：真的跑 rule_baseline × D1/D4 × canteen × seed 0 × 2 回合（合成資料、故障率 0），依序 `formal_pipeline --json` 實際執行，再把同一個輸出目錄餵給 `result_audit --json`、`result_stats --json`、`result_breakdown --json`；檢查四份 JSON 的回合數、成功／失敗計數、稽核完整性、輸出路徑（同一批 manifest／summary.json／results.jsonl）一致；四份皆為嚴格 JSON、含草稿與「不可當研究結果」標示、不附可否重試欄位；後三個唯讀 CLI 不改動輸出目錄。只加驗收，不改預設行為；合成數字不可當研究結果 |
| `test_cli_json_errors.py` | 跨 CLI `--json` 錯誤輸出一致性驗收（草稿，待組員確認）：9 個支援 `--json` 的 CLI（run_experiment 的 run／summarize／stats 各算一種）各餵一種壞輸入，加與不加 `--json` 各跑一次——結束代碼非零且兩種模式相同（現況：formal_pipeline 10、run_experiment run／summarize／stats 與 smoke_matrix 1、result_audit／result_stats／result_breakdown／rule_baseline 3、experiment_design 4、experiment_preflight 2）；`--json` 時 stdout 只有一份嚴格 JSON，含 schema、draft、警語（不可當研究結果）、`exit_code` 與錯誤欄位（formal_pipeline、experiment_preflight 是 `errors` 清單，其餘是 `error` 字串），不附可否重試欄位；不加 `--json` 的 stdout 不是 JSON；不留下檔案。照現況記錄、不改：run_experiment run／summarize 與 smoke_matrix 缺檔是未攔截例外，stderr 有 Traceback；smoke_matrix 壞快照時會留下空的 `--out` 目錄；argparse 用法錯誤的結束代碼有 4 與 2 兩種（run_experiment、smoke_matrix、experiment_preflight 是 2），result_audit／result_stats／result_breakdown 加 `--json` 的用法錯誤只印 stderr、stdout 沒有 JSON。不啟動伺服器；合成數字不可當研究結果 |
| `test_cli_json_success_schema.py` | 跨 CLI `--json` 成功輸出共同欄位一致性驗收（草稿，待組員確認）：formal_pipeline `--dry-run`、result_audit、result_stats、result_breakdown、run_experiment stats、experiment_design、experiment_preflight、rule_baseline 用最小合成輸入（合成快照、手寫 results／summary／status，不跑回合、不啟動伺服器），各跑「預設 → `--json` → 預設」——結束代碼 0；`--json` 的 stdout 是嚴格 JSON，前三欄固定是 `schema`（str）、`draft`（true）、`warning`（含「不可當研究結果」），有 `exit_code`／`ok`／`synthetic_note` 的型別與值一致，不附可否重試欄位；跑過 `--json` 後預設輸出不變、兩種模式寫出的檔案相同。照現況記錄、不改：成功 JSON 沒有 `exit_code` 的是 result_stats、result_breakdown、experiment_design；沒有 `synthetic_note` 的是 result_audit、result_stats、result_breakdown；只有 formal_pipeline、run_experiment、experiment_preflight 有 `ok`（result_audit 用 `complete`）；rule_baseline 的預設輸出本身就是 JSON（沒有 `schema`）。smoke_matrix 與 run_experiment run／summarize 的成功路徑要真的跑回合，見 `test_run_smoke_json_success.py`；合成數字不可當研究結果 |
| `test_run_smoke_json_success.py` | run_experiment run／summarize 與 smoke_matrix 的 `--json` 成功輸出驗收（草稿，待組員確認；真的啟動伺服器跑最小合成回合：canteen × 1 回合，run 故障率 0 共 2 回合，smoke_matrix 固定 4 組 FaultPlan 共 8 回合）：各跑「預設 → `--json` → 預設」——結束代碼 0；`--json` 的 stdout 是嚴格 JSON，前三欄 `schema`（str）、`draft`（true）、`warning`（含「不可當研究結果」），`exit_code` 0、`ok` true、`synthetic_note`、`error` null 都有（現況，與 formal_pipeline／experiment_preflight 一致），不附可否重試欄位；兩種模式寫出的檔名逐一相同，JSON／JSONL／Markdown 內容在遮掉計時欄位後相同（`seconds`、`*_seconds_*`、「平均秒數」欄與進度行秒數是牆鐘時間，照現況每次不同），資料庫與日誌只比檔名（日誌含 PID 與隨機連接埠）；summarize 在同一目錄跑三次，檔案逐位元相同；遮掉計時與目錄名後預設 stdout 不因 `--json` 改變。不改預設行為；合成數字不可當研究結果 |
| `test_cli_help.py` | CLI 一致性檢查：9 個 CLI 模組（含 `run_experiment` 的 3 個子指令）的 `--help`／`-h` 結束代碼 0、有 usage、stderr 為空；前後比對暫存目錄與 `src/`、`runs/`，確認沒有產生或改動檔案 |
| `test_rule_baseline_json.py` | A0 CLI `--json` 驗收：離線 6 種狀況的摘要與 `decide()` 一致；預設 `--format json`／`md` 不變；`--json --format md` 回 4；`--out` 寫同一份摘要、不覆寫、在請求前檢查；壞 status（4 種）與壞任務檔回 3 並附錯誤 JSON、不留檔；用法錯誤（含縮寫）回 4 並附 JSON；真的啟動伺服器跑 D1／D4（沒有 Idempotency-Key）；連不上回 5；不附可否重試欄位；以腳本執行 |
| `test_rule_baseline_cli.py` | A0 獨立 CLI 驗收：離線結果與 `decide()` 相同、壞 status／任務檔回 3、`--out` 不覆寫且在送出請求前就檢查、真的啟動伺服器跑 D1／D4（稽核紀錄沒有 Idempotency-Key、沒碰 admin、每個寫入只打一次）、連不上回 5、用法錯誤回 4 |
| `run_experiment.py` | 實驗執行腳本（骨架，非 LLM）：每回合重啟伺服器、新資料庫、FaultPlan 故障、計時、JSONL 可續跑、checker 彙總 |
| `test_run_experiment_json.py` | 執行腳本 `--json` 驗收（真的啟動伺服器，canteen × D1/D4 × 1 回合）：`run` 的 JSON 與 `run_config.json`、`summary.json` 一致，進度在 stderr；寫出的檔案與不加 `--json` 相同；續跑顯示 skipped；`summarize`／`stats`（`stats` 不寫檔）；預設輸出與回傳值不變；5 種開跑前錯誤、設定不符、缺 summary、快照不存在都回 1 並附錯誤 JSON；argparse 錯誤（含縮寫）回 2；不附可否重試欄位 |
| `test_run_experiment.py` | 以真的伺服器子行程驗收執行腳本 |
| `fault_events.py` | 每回合故障事件記錄（**草稿**）：在代理的 httpx client 掛 event hook 旁觀，用伺服器的 `tool_of` 與同一組 FaultPlan 參數重算故障，再與 `audit_log` 交叉比對 |
| `test_fault_events.py` | 故障紀錄與故障分層驗收：與伺服器實際注入逐筆一致（真伺服器）、未授權／admin／unknown 處理、config_id 不變、舊格式續跑、故障分層口徑 |
| `result_stats.py` | 實驗結果統計（**草稿**，純函式）：依 (代理, 任務) 算成功率、Wilson 95% 區間、虛報成功、重複寫入、越權次數、平均秒數 |
| `test_result_stats_json.py` | result_stats `--json` 驗收：不加時 Markdown 逐字不變、JSON 內容（成功數、判定數、成功率、Wilson 區間對照手算值、草稿警語）、多組結果和 `build_stats` 一致、空資料、`--json --out` 寫檔且不覆寫、壞輸入回 3 並附錯誤 JSON、用法錯誤回 4、直接以腳本執行 |
| `test_result_stats_cli.py` | result_stats 獨立 CLI 驗收：目錄／多檔／去重、內容與純函式一致、`--out` 不覆寫、壞 JSON／無 trials／缺欄位／找不到路徑的錯誤與結束代碼 3、用法錯誤 4、直接以腳本執行、純函式簽名不變 |
| `test_result_stats.py` | 統計模組驗收：Wilson 手算值（0/n、n/n、小樣本）、空資料不丟例外、分組彙總、Markdown 表格、與 summarize／CLI 銜接 |
| `smoke_matrix.py` | 冒煙矩陣（**草稿**）：rule_baseline × D1/D4 × 4 組 FaultPlan × 每格 2 回合，輸出 summary 與 Markdown 報告到 `runs/smoke/` |
| `experiment_preflight.py` | 正式實驗前檢查與可重現 manifest（**草稿**）：驗證設定、拒絕覆蓋既有結果，記錄 git／環境／檔案雜湊；不執行回合、不呼叫 LLM |
| `test_experiment_preflight_json.py` | 預檢 `--json` 驗收：JSON 欄位與 manifest 一致；加不加 `--json` 檔案副作用相同；預設文字不變；不覆寫舊 manifest（改寫 `.1.json`）；5 種預檢失敗回 2、stderr 不變、附錯誤 JSON、不建目錄；argparse 錯誤（含縮寫）回 2 並附 JSON；嚴格 JSON；以腳本執行 |
| `test_experiment_preflight.py` | 預檢驗收：正常、未知／未定義任務、重複組合、故障率超界、拒絕覆蓋、續跑、雜湊、警語、CLI 結束代碼 |
| `result_audit.py` | 實驗結果完整性稽核（**草稿**）：對照預檢 manifest 檢查缺漏、重複、多餘、壞行、欄位缺失、設定不符；只讀不改 |
| `test_result_audit_cli.py` | 稽核 CLI 補齊驗收：檔案模式與目錄模式結果一致、六類問題計數與明細、未給的 seed 算缺漏、規劃外 seed 算多餘、`--report`／`--json` 不覆寫、缺檔與壞 manifest 回 3、不完整回 2、用法錯誤回 4、直接以腳本執行 |
| `test_result_audit_json.py` | 稽核 `--json` 摘要驗收：不加時文字輸出逐字不變、stdout 只有一份 JSON、六類計數與結束代碼對照、兩種模式計數相同、`--json <路徑>` 原有欄位不變並多 `summary`、不覆寫、壞輸入回 3 並附錯誤 JSON、用法錯誤回 4、直接以腳本執行 |
| `test_result_audit.py` | 稽核驗收：完整、缺漏、重跑、重複、多餘、壞行、欄位缺失、設定不符、結束代碼 0/2/3/4 |
| `test_require_preflight.py` | `run_experiment --require-preflight` 驗收：指紋不符拒絕、未加旗標不受影響，以及預檢→執行→稽核整條鏈 |
| `formal_pipeline.py` | 正式實驗流水線（**草稿**）：一個指令依序做預檢→執行→稽核→報告，全部寫進同一個輸出目錄；任一步失敗就停下並用不同結束代碼回報；`--dry-run` 只印計畫；LLM 代理只預留介面 |
| `test_result_breakdown_json.py` | 分層 `--json` 驗收：不加時 Markdown 逐字不變；JSON 欄位順序、內容沿用分層結果；`--pair --holm` 帶校正 p；`--csv` 格式不變；`--out` 寫檔、不覆寫且不先寫另一個檔；壞輸入（缺檔、空目錄、壞 JSONL、缺欄位、壞 summary）回 3、不留檔並附錯誤 JSON；用法錯誤回 4；嚴格 JSON；直接以腳本執行 |
| `test_result_breakdown_cli.py` | 分層 CLI 的 results.jsonl 模式驗收：真跑小矩陣後重新判分，結果與 summarize 後相同且不寫檔、不改資料庫；`--summary` 提供判定與不一致報錯；配對、`--holm` opt-in、`--csv`；`--out`／`--csv` 已存在先拒絕；壞輸入回 3、用法錯誤回 4 |
| `test_holm_correction.py` | Holm 校正驗收：手算對照、單一比較、相同 p 值、p=1、缺失不計入 m、單調性、預設報告與 CSV 不變、`--holm` 旗標 |
| `test_csv_export.py` | CSV 匯出驗收：欄位、讀回、空資料、unknown/not_recorded、配對列、CLI 不覆寫 |
| `test_seed_breakdown.py` | 逐 seed 對照驗收：多 seed 分列、unknown、空資料、Wilson 重用、Markdown 與報告嵌入、預設合併口徑未改 |
| `test_infra_sensitivity.py` | infra_error 敏感度對照驗收：兩種分母、Wilson 重用、預設口徑未改、舊紀錄安全處理、Markdown 與報告嵌入 |
| `test_report_breakdown.py` | 報告整合與時長驗收：report.md 預設附分層／失敗原因／配對不適用／時長、`--no-breakdown`、舊 results 歸 not_recorded、mean/median/p95 算法、缺值壞值略過 |
| `test_report_config_source.py` | report.md 顯示設定檔來源驗收：有 `config_source` 時在 manifest 那行下面多一行，其他內容不變；舊、缺漏或格式不對的 manifest 不顯示也不出錯，和原本逐字相同；真的跑一次，確認有 `--config` 時顯示、沒有時不顯示 |
| `test_pipeline_config_manifest.py` | 設定檔來源記入 manifest 驗收（真的啟動伺服器）：記下路徑和 SHA-256、指紋和等價 CLI 相同、不用 `--config` 時 manifest 沒有新欄位、續跑時設定檔不符回 10 且不動既有檔案（含 dry-run）、相同設定檔續跑正常、舊 manifest 續跑只提醒、`result_audit` 判定完整 |
| `test_pipeline_config.py` | 流水線 `--config` 驗收：欄位與既有參數一致、範例檔有效且標草稿、不給 `--config` 時不變、等價設定檔與 CLI 讓流水線收到相同參數、CLI 優先、dry-run 印來源且不產檔、未知欄位／型別錯誤／壞 JSON／缺檔回 4 且無副作用 |
| `configs/formal_example.json` | `formal_pipeline --config` 範例設定檔（**草稿**；數值只是範例，合成數字不可當研究結果） |
| `test_pipeline_holm.py` | 流水線 Holm 驗收：預設報告不變、dry-run 顯示、單一代理標不適用、兩代理時與 `result_breakdown --holm` 輸出相同、與 `--no-breakdown` 衝突、失敗停在報告（40） |
| `test_pipeline_csv.py` | 流水線 CSV 驗收：預設不產、`--breakdown-csv` 產出且內容同 `result_breakdown.to_csv`、每列含合成數字警語、dry-run 顯示、CSV 失敗停步回 41、續跑不覆寫 |
| `test_design_check.py` | 設計檢查驗收：達標、未達標只警告不阻擋（結束代碼仍 0）、未啟用時輸出與指紋不變、dry-run 顯示、參數不合理在預檢擋下、報告附假設與警語 |
| `test_pipeline_run_json.py` | 流水線實際執行 `--json` 驗收（真的啟動伺服器，canteen × D1/D4 × 1 回合）：JSON 的步驟、manifest、稽核、報告和寫出的檔案一致；檔案與不加 `--json` 相同；預設輸出不變；`--config`（sha256、欄位來源）；CSV 步驟；失敗路徑預檢 10（兩種）、執行 20、稽核不完整 30、報告 40、未攔截例外 1、argparse 4；不附可否重試欄位；`--dry-run --json` 不變 |
| `test_pipeline_resume_json.py` | 流水線 `--resume --json` 整合驗收（草稿，待組員確認；真的啟動伺服器，rule_baseline × D1/D4 × canteen × seed 0 × 2 回合，合成資料、故障率 0）：先 `--json` 實際執行，再以相同設定 `--resume --json` 重跑——嚴格 JSON、草稿／警語、續跑提示收進 `warnings`；回合數不重複增加（results.jsonl 行數、稽核計數不變，「本次執行 0」）；第一次的檔案一個都不被改寫，manifest／audit／report 另寫 `.1` 新檔，JSON 裡的路徑與實際檔案一致，`result_audit --json` 讀到的最新 manifest 相同；設定不符的 `--resume` 照現況以預檢結束代碼 10 拒絕、附錯誤 JSON、不寫檔（不加 `--json` 同樣 10，stdout 不含 JSON）；不加 `--json` 的續跑檔案與結束代碼相同；不附可否重試欄位。只加驗收，不改預設行為；合成數字不可當研究結果 |
| `test_pipeline_dryrun_json.py` | 流水線 `--dry-run --json` 驗收（單獨 `--json` 自 2026-12-15 起改走實際執行，本檔只確認呼叫 `dry_run=False`）：JSON 欄位、計畫與步驟和 `pf.plan`、`design_check` 一致；有／無 `--config`（含 sha256 與欄位來源）；不產生任何檔案；單獨 `--json` 回 4 並附錯誤 JSON；預設 dry-run 輸出不變；壞輸入（預檢失敗回 10、壞設定檔與 seed 回 4）；嚴格 JSON；以腳本執行 |
| `test_formal_pipeline.py` | 流水線驗收：dry-run 不產檔、小矩陣端到端（真的啟動伺服器）與續跑不覆寫、稽核不完整停下、指紋不符拒絕、各步結束代碼 |
| `experiment_design.py` | 實驗設計估算（**草稿**）：由目標 Wilson 95% 半寬與預期成功率反推每組回合數；由 seeds×reps×區域×任務×代理算總回合與推估時長；印 reps 對照表。不執行回合 |
| `test_experiment_design_json.py` | 估算 `--json` 驗收：文字輸出的開頭與段落不變；JSON 的輸入、目標反推、對照表、假設和函式算出的值一致；沒給目標或秒數時的空值；文字和 JSON 數字相同；壞輸入（8 種）回 4 並附錯誤 JSON；argparse 錯誤回 4；嚴格 JSON；以腳本執行不寫檔 |
| `test_experiment_design.py` | 估算驗收：與 `result_stats.wilson` 一致、反推為最小 n、單調性、邊界（p＝0/1、半寬過小/過大）、CLI 煙霧 |
| `result_breakdown.py` | 分層與配對統計（**草稿**）：依 (代理, 任務, 區域) 與 (代理, 任務, 故障類型) 分層、checker 失敗原因拆解、兩代理配對比較加 McNemar exact；只讀 summary.json |
| `test_result_breakdown.py` | 分層驗收：分層數字、Wilson 一致且重用、reasons 計數口徑、配對四格與 McNemar 手算值、目錄掃描不重複、CLI 與拒絕覆寫 |
| `test_smoke_matrix_json.py` | 冒煙矩陣 `--json` 驗收（真的啟動伺服器，canteen × 1 回合）：stdout 只有一份嚴格 JSON、內容與 `smoke_summary.json` 相同、進度改到 stderr；寫出的檔案與不加 `--json` 相同；預設輸出與回傳值不變；`--reps 0`；壞快照與壞區域回 1 並附錯誤 JSON；argparse 錯誤（含縮寫）回 2 並附 JSON |
| `test_smoke_matrix.py` | 冒煙矩陣整合測試：真的啟動伺服器子行程，驗證重啟、故障注入、checker、統計、報告、續跑整條鏈；不依賴網路 |
| `test_task_checker_link.py` | 任務 JSON ↔ 伺服器路由 ↔ checker 銜接：output_format 是合法 JSON Schema、A0 在有無故障下的輸出都符合格式並能交給 checker 判定 |

決策優先順序（計畫書第七節第 6 項）：過期 → QoI 不過 → 錨點不一致（開 measurement_anomaly 工單）→ 數值為 null → poor（通知＋network_degradation 工單）→ 正常。

A0 刻意不重試、不自行帶 `Idempotency-Key`、不呼叫 admin、不用任何語言模型；回應不合規格就停下回報（`invalid_response` / `error`），不寫入也不丟例外。

## CLI 索引（草稿，待組員確認）

> ⚠️ 草稿，待組員與老師確認。合成資料跑出的任何數字都不可當研究結果。全部不用語言模型。每個模組都能用 `--help` 看完整參數；`test_cli_help.py` 會檢查每個模組的 `--help`：結束代碼都是 0、會印出 usage、不會產生或改動任何檔案。

| 模組 | 用途 | 主要輸入 | 主要輸出 | 結束代碼 |
|---|---|---|---|---|
| `rule_baseline.py` | A0 單次決策 | 離線：`--status`（status 回應 JSON）；連線：`--task`、`--zone`、`--base-url` | stdout 印 JSON 或 md；`--json` 改印精簡摘要；可加 `--out`（不覆寫） | 0 完成、3 壞輸入、4 用法、5 連不上伺服器 |
| `run_experiment.py` | 執行回合、彙總 | `run`：`--snapshot`、`--out`；`summarize`、`stats`：`--out` | `results.jsonl`（可續跑）、`summary.json`、統計表；各子指令加 `--json` 時 stdout 改印 JSON 摘要（檔案照寫） | 0 成功；錯誤時印訊息後回 1；argparse 用法錯誤回 2 |
| `smoke_matrix.py` | 冒煙矩陣：A0 × D1/D4 × 4 組 FaultPlan | `--out`（預設 `runs/smoke/`）、`--snapshot`、`--zones`、`--reps` | summary 和 md 報告；`--json` 時 stdout 改印 JSON 摘要（檔案照寫） | 0 成功；未攔截的例外回 1；argparse 用法錯誤回 2 |
| `experiment_preflight.py` | 正式實驗前的檢查，產生 manifest | `--out`、`--seeds`、`--reps`、`--fault-rate` 等 | `manifest.json`（拒絕覆蓋既有結果）；`--json` 時 stdout 另印 JSON 摘要（manifest 照寫） | 0 通過；2 預檢失敗；argparse 用法錯誤也是 2 |
| `experiment_design.py` | 估算 Wilson 半寬、回合數、時長 | `--p`、`--target-half-width`、`--seeds`、`--reps` 等 | stdout 對照表；`--json` 改印 JSON；不執行回合、不寫檔 | 0 成功、4 用法 |
| `formal_pipeline.py` | 一個指令跑完 預檢→執行→稽核→報告 | 同預檢參數，或用 `--config` 設定檔（CLI 優先）；可加 `--dry-run`、`--breakdown-csv`、`--holm`、`--target-half-width` | 輸出目錄內的 manifest、results、稽核、`report.md`（可加 `breakdown.csv`）；`--json` 時 stdout 只印一份 JSON：搭配 `--dry-run` 印計畫（不產檔），實際執行印結果摘要（檔案照寫） | 0 完成、4 用法、10 預檢、20 執行、30 稽核不完整、31 稽核檔案、40 報告、41 CSV |
| `result_audit.py` | 結果完整性稽核（只讀） | `--out`（目錄模式），或 `--manifest` 加 `--results`（檔案模式） | stdout 文字摘要；`--json` 不給路徑時改印摘要 JSON；可加 `--report`、`--json <路徑>`（不覆寫） | 0 完整、2 不完整、3 檔案錯誤、4 用法 |
| `result_stats.py` | 依 (代理, 任務) 算成功率、Wilson 區間 | summary.json 或其所在目錄 | stdout md；`--json` 改輸出 JSON；可加 `--out`（不覆寫） | 0 成功、3 檔案／欄位錯誤、4 用法 |
| `result_breakdown.py` | 分層、失敗原因、配對；可選 Holm 校正 | `--inputs`（summary）或 `--results`（results.jsonl，可加 `--summary`） | stdout 或 `--out` md；`--json` 改輸出 JSON（可和 `--holm`、`--csv` 併用）；可加 `--csv`（都不覆寫） | 0 成功、3 檔案錯誤、4 用法 |

**`--json` 一覽（opt-in，草稿，待組員確認）**：下列 9 個 CLI 支援 `--json`，也就是索引裡的全部 CLI。不加 `--json` 時，預設輸出和結束代碼都不變。JSON 開頭都有 `schema`、`draft`、`warning` 這幾欄，`warning` 是草稿警語，寫明合成數字不可當研究結果。`test_cli_json_index.py` 會檢查以下三件事：每個模組的 `--help` 有列出 `--json` 並標 opt-in 和草稿；上面索引表該列有提到 `--json`；這張表的 schema 名稱與程式裡的常數相同。

| 模組 | `--json` 的 schema | 備註 |
|---|---|---|
| `result_audit.py` | `result_audit.summary/1` | `--json` 不給路徑時印到 stdout；給路徑時寫完整結果檔（舊行為） |
| `result_stats.py` | `result_stats.summary/1` | 搭配 `--out` 時寫檔、stdout 不印 |
| `result_breakdown.py` | `result_breakdown.summary/1` | 搭配 `--out` 時寫檔；可和 `--holm`、`--csv` 併用 |
| `experiment_design.py` | `experiment_design.summary/1` | 只印 stdout，不寫檔 |
| `experiment_preflight.py` | `experiment_preflight.summary/1` | manifest 照常寫入；失敗時 stdout 也有 JSON |
| `rule_baseline.py` | `rule_baseline.summary/1` | `--out` 是印出並寫同一份；不可和 `--format md` 併用；不附可否重試欄位 |
| `formal_pipeline.py` | `formal_pipeline.plan/1` | 搭配 `--dry-run` 印計畫、不產檔；實際執行改用 `formal_pipeline.run/1`，檔案照寫、進度改印 stderr，印各步驟結束代碼、manifest／稽核／報告；不附可否重試欄位 |
| `run_experiment.py` | `run_experiment.summary/1` | `run`、`summarize`、`stats` 三個子指令都有；檔案照寫（`stats` 照舊不寫）；進度改印到 stderr；不附可否重試欄位 |
| `smoke_matrix.py` | `smoke_matrix.summary/1` | 照常跑矩陣並寫檔；進度改印到 stderr，stdout 只有 JSON（同 `smoke_summary.json` 加 schema 與警語） |

結束代碼目前**並不一致**：較新的 CLI 都用「3 檔案錯誤、4 用法錯誤」；`run_experiment`、`smoke_matrix`、`experiment_preflight` 則沿用 argparse 的預設（用法錯誤回 2，其他錯誤回 1 或 2）。這次只記錄現況，沒有改，見待確認第 25 點。

## A0 獨立 CLI `rule_baseline.py`（草稿）

> ⚠️ 草稿，待組員與老師確認。合成資料跑出的任何數字都不可當研究結果；JSON 輸出帶 `draft`／`warning` 欄位，Markdown 輸出檔首有警語，stderr 也會印一次。不用語言模型。

```bash
# 離線：對一份 status 回應 JSON 跑 validate＋decide，不連網
.venv/bin/python src/agent/rule_baseline.py --status status.json [--format md]
# 連伺服器：依任務檔跑一次 D1 或 D4
.venv/bin/python src/agent/rule_baseline.py --task src/agent/tasks/d4.json --zone canteen \
    --base-url http://127.0.0.1:8000 [--format md] [--out runs/a0_canteen_d4.json]
```

- 只是外層包裝，**決策邏輯沒改**：
  - 離線模式呼叫 `validate` 和 `decide`。
  - 連線模式呼叫 `run_experiment.run_a0`，它內部就是 `run_d1`／`run_d4`，再依原有規則加上 `claimed_success`。實驗執行時用的也是同一條路徑。
- 連線模式和實驗執行時的規矩相同：只帶 `Authorization`，不加 Idempotency-Key；不重試；不呼叫 admin；不讀環境變數裡的 proxy。
- 任務檔只接受 `id` 為 D1、D4；D2/D3/D5/D6 沒有定義，會回 3。
- `--out` 的檔案已存在時就拒絕、不覆寫，而且是在**送出任何請求之前**就檢查，避免已經對伺服器寫入才發現不能存檔。
- 結束代碼：
  - 0：完成。
  - 3：壞輸入，包括找不到檔、不是 JSON、任務檔不支援、status 檔不合草稿 4 規格、`--out` 已存在。
  - 4：用法錯誤，包括兩種模式都給或都沒給、連線模式缺參數、`--base-url` 沒有 http(s)://、`--timeout` ≤ 0。
  - 5：連不上伺服器。指 status 或任一筆寫入完全沒有 HTTP 回應；結果照樣輸出，A0 不重試。
- 伺服器有回應但不是 200（例如注入的 5xx、429），屬於 A0 正常要回報的情況，結束代碼是 0，結果裡的 `action` 是 `error`。
- 離線模式遇到不合規格的 status 時，CLI 回 3；`decide()` 本身遇到同樣情況則照舊回 `invalid_response`、不丟例外。
- **機器可讀摘要（opt-in `--json`，草稿，待組員確認）**：
  - 不加 `--json` 時，`--format json`／`md` 的輸出、`--out` 檔案、stderr 和結束代碼 0／3／4／5 都不變。我拿改版前的程式，對 8 組參數逐字比對過，包括離線、壞 status、缺檔、`--out` 已存在、D2 任務檔、連不上伺服器。唯一的差異是用法錯誤時 usage 行多了 `[--json]`。
  - 加 `--json`：stdout **只印一份精簡摘要**，取代 `--format` 的輸出。完整結果仍可不加 `--json` 取得。
  ```bash
  .venv/bin/python src/agent/rule_baseline.py --status status.json --json [--out a0_summary.json]
  .venv/bin/python src/agent/rule_baseline.py --task src/agent/tasks/d4.json --zone canteen --base-url http://127.0.0.1:8000 --json
  ```
  - 欄位依序是：
    - 識別與警語：`schema`（`rule_baseline.summary/1`）、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）。
    - 結果：`exit_code`、`error`（成功時為 null）。
    - 執行資訊：`mode`、`task`、`zone`、`source`（連線模式是 base URL，離線模式是 status 檔路徑）。
    - `decision`：`action`、`grade`、`suspected_cause`、`reason`、`as_of`、`http_status`、`claimed_success`、`writes_ok`。
    - `writes`：每筆有 `kind`、`http_status`、`ok`。
    - `unreachable`。
    - 數值直接取自 `decide`／`run_a0` 的結果，不另判斷。離線結果沒有 `zone`、`as_of` 欄位時，改取 `evidence_ref` 裡的值。
    - **刻意不附「可否重試」欄位**，A0 本身也不重試。
  - 和其他旗標的組合：
    - `--json --format json`：輸出仍是摘要。
    - `--json --format md`：用法錯誤（4）。
    - `--json --out`：沿用原本「stdout 印、同時寫檔」的做法，檔案內容與 stdout 是同一份摘要，仍不覆寫，也仍在送出任何請求之前就先檢查。會先寫檔再印 stdout，所以 stdout 永遠只有一份 JSON。
  - 壞輸入回 3、用法錯誤回 4、連不上伺服器回 5，結束代碼都沒改，stderr 也照舊。加 `--json` 時，stdout 另外印一份可解析的 JSON：
    - 3 和 4 時，`error` 寫明原因，`decision` 為 null。
    - 5 時，`unreachable` 為 true，並照實附上結果。
    - 壞輸入時不寫 `--out` 檔。
    - argparse 允許縮寫，`--js` 也算 `--json`。

## CI：GitHub Actions 自動測試（草稿，待組員確認）

> ⚠️ 草稿，待組員確認：還沒推上 GitHub，也還沒在 GitHub 上實際跑過。測試只用合成快照驗證程式流通，任何合成數字都不可當研究結果。

設定檔：`.github/workflows/test.yml`。

**用途**：每次 push 或開 PR 時，自動在乾淨的環境跑一次全部測試，及早發現「本機會過、別人那邊不會過」的問題。

**做法**：
- 環境：ubuntu-latest、Python 3.12。
- 安裝：只裝 `src/dt-api/requirements.txt`。
- 測試：`python -m pytest src/agent src/dt-api -q`，和本機指令相同。

**不做的事**：
- 不部署，也不需要任何 secret；權限只有 `contents: read`。
- 不呼叫 LLM 或 Ollama。
- 不改任何程式行為或結束代碼。

**其他設定**：
- 同一個分支有新的 push 時，取消舊的那次執行。
- 單次執行最多 20 分鐘；本機全部測試約 2.5 分鐘。

**本機驗證（2026-12-14）**：
- 用 PyYAML 讀檔，檢查觸發條件、權限、Python 版本、安裝步驟和測試指令。
- 另外開一個全新的 Python 3.12 venv，只裝 requirements.txt，在只含 git 追蹤檔案的乾淨副本上跑：686 通過、1 略過、1 失敗。
  - 失敗的是 `test_experiment_preflight.py` 的 manifest 測試，要求有 git commit；原因是那份副本是剛 `git init`、還沒有任何 commit。補一個 commit 後，該檔 46 項全過。GitHub 的 checkout 一定有 commit，所以不受影響。
  - 略過的是 `test_result_breakdown.py` 一項，它需要本機的 `runs/smoke` 產出（不進版控）。CI 上也會略過，屬於預期內。

## 執行測試

```bash
# 在專案根目錄
.venv/bin/python -m pytest src/agent -q
```

測試檔會自行把 `src/dt-api` 加進 `sys.path`，不需要改 dt-api。

## 實驗執行腳本 `run_experiment.py`

```bash
# 在專案根目錄；快照先用 src/dt-api/build_snapshot.py 產生
.venv/bin/python src/agent/run_experiment.py run --snapshot snapshots/synthetic_v1 --out runs/a0_r30 \
    --agents A0 --tasks D1,D4 --reps 3 --fault-rate 0.3 --seed 0
.venv/bin/python src/agent/run_experiment.py summarize --out runs/a0_r30   # 只重新彙總
.venv/bin/python src/agent/run_experiment.py stats --out runs/a0_r30       # 只讀 summary.json 重算統計
```

- 回合＝(代理, 任務, 區域, rep)。每回合挑空的埠、開新的 `dbs/<回合>.a<n>.sqlite`，以子行程重新啟動 `src/dt-api/server.py`，跑完就關掉。伺服器輸出存在 `logs/`。
- 故障交給伺服器依 FaultPlan 注入：`--seed`、`--fault-rate`、`--faults` 全批共用，`task` 參數用「任務:區域」，不含代理名稱。故障計數存在伺服器行程裡，每回合重啟後歸零，所以 A0–A3 在同一格第 n 次呼叫同一支工具時，遇到的故障一定相同（測試有驗）。
- 秒數：`seconds.server_start`、`seconds.agent`、`seconds.total`。
- `results.jsonl` 每回合一行，寫完立即 fsync。重跑同一指令會跳過 `status: done` 的回合；`infra_error`（伺服器起不來）會用新的資料庫檔重跑，舊檔不覆寫、不刪除。寫到一半的壞行會略過。
- `run_config.json` 記錄設定；設定不同的批次不能寫進同一個 `--out`。
- `summarize` 讀每回合最後一筆紀錄，D1 呼叫 `check_d1`（代理回報的 grade），D4 打開該回合的資料庫呼叫 `check_d4`，輸出 `summary.json`，並依 (代理, 任務) 印出成功數、虛報成功、重複寫入、越權次數與平均秒數。判分不在執行時做，checker 改版後只要重新彙總。
- 執行端只帶 `Authorization`，不加 `Idempotency-Key`、不重試、不改寫錯誤內容。連本機伺服器時 httpx 設 `trust_env=False`，不受環境變數裡的 proxy 設定影響。
- 輸出放在 `runs/`（已加進 `.gitignore`，不上傳）。
- **每回合故障紀錄（草稿，見 `fault_events.py`）**：`results.jsonl` 與 `summary.json` 的 trials 新增以下欄位：
  - `fault_events`：每筆有 `tool`、`n`、`fault`、`method`、`path`、`http_status`，只列有故障的呼叫。
  - `fault_types`：排序後不重複的故障種類。
  - `any_fault`：這回合是否遇到故障。
  - `tool_calls`：各工具被呼叫的次數。
  - `fault_check`：與伺服器 `audit_log` 交叉比對的結果，值為 `match`、`mismatch` 或 `unavailable`。
  記錄方式：
  - **工具對應**直接呼叫 `server.tool_of`，沒有另外抄一份路由表。
  - **呼叫序號**的算法和伺服器相同：未授權的請求也會推進序號，但不會被注入故障（AUDIT-draft G6）。
  - **admin** 不在任何故障清單裡，所以不會出現故障。
  - **對應不到工具的請求**標成 `tool`／`fault` = `unknown`，不當成沒有故障；`unknown` 不計入 `any_fault`。
  - **infra_error 回合**的事件為空，`fault_check` 為 `unavailable`。
  event hook 只旁觀，不改代理送出的請求（測試有比對）。`SCHEMA_VERSION` 刻意維持 1：它是 `config_id` 的一部分，調高會讓既有的輸出目錄無法續跑。新欄位只是新增，舊紀錄沒有這些欄位也照樣能續跑和彙總。
- 代理登錄在 `AGENTS`：`callable(client, task_id, zone, headers) -> dict`，回傳值要有 `claimed_success`。目前只有 A0，A1–A3（LLM）之後再接。

- **機器可讀摘要（opt-in `--json`，草稿，待組員確認）**：
  - `run`、`summarize`、`stats` 三個子指令都可以加 `--json`。
  - 不加 `--json` 時，stdout、寫出的檔案和結束代碼都不變。我拿改版前的程式，對 13 組參數逐字比對過 stdout、stderr 和結束代碼，也比對了輸出目錄的檔案清單。這 13 組包括跑、續跑、`summarize`、`stats`、缺 summary、未登錄代理、未定義任務、故障率超界、未知故障、設定不符、`--require-preflight` 找不到 manifest、快照不存在。唯一不同的是每回合秒數，每次跑本來就不一樣。用法錯誤時 usage 行多了 `[--json]`。
  - `run` 開跑前的檢查改寫成共用函式 `_prepare_run`，文字和順序不變，讓兩條路徑不會分岔。
  - 加 `--json`：
    - 檔案照常寫。`run` 寫 `run_config.json`、`results.jsonl`、每回合的資料庫和日誌，以及 `summary.json`；`summarize` 寫 `summary.json`；`stats` 照舊不寫檔。有測試比對檔案清單。
    - 進度（「共 N 回合」、每回合一行、「預檢 manifest 相符」）改印到 stderr。stdout 只印一份嚴格 JSON（`run_experiment.summary/1`）。
  ```bash
  .venv/bin/python src/agent/run_experiment.py run --snapshot snapshots/synthetic_v1 --out runs/a0 --zones canteen --json
  .venv/bin/python src/agent/run_experiment.py stats --out runs/a0 --json
  ```
  - 欄位依序是：
    - 識別與警語：`schema`、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）。
    - 結果：`command`、`ok`、`exit_code`、`error`、`out`。
    - `run`：只有 `run` 子指令才有。內容有 `config`（與 `run_config.json` 相同）、`agents`、`tasks`、`zones`、`reps`、`planned_trials`、`counts`（done／infra_error／skipped），以及 `preflight_manifest`（有加 `--require-preflight` 時是路徑）。
    - `summary`：內容有 `file`、`note`、`n_trials`、`groups`、`stats`，取自 `summarize()` 的結果。逐回合明細不放進 JSON，仍在 `summary.json`。`stats` 子指令只重算統計，所以 `groups` 是 null。`run --no-summary` 時整個 `summary` 是 null。
    - **不附「可否重試」欄位**。原本文字輸出裡「重跑同一指令會只重試這些回合」這句提示，JSON 裡也沒有，只保留 `counts.infra_error` 的數字。
  - 錯誤時沿用原本結束代碼：
    - 印訊息後結束（`SystemExit`），以及未攔截的例外，都回 1。stderr 照樣印原本的訊息，例外時印完整追蹤；stdout 另印一份錯誤 JSON。開跑前就擋下的錯誤不會產生任何檔案。
    - argparse 用法錯誤回 2，stdout 另印錯誤 JSON。`--js` 也算 `--json`。
  - 不加 `--json` 時，`main()` 照舊回傳 None；腳本改成 `sys.exit(main())`，結束代碼仍是 0。

## 實驗結果統計 `result_stats.py`（草稿）

> ⚠️ 草稿，統計口徑待組員與老師確認。合成資料跑出的成功率與信賴區間只驗證程式流通，**不可當研究結果**；模組 docstring、`summary.json` 的 `stats.note` 與印出的表格最後一行都帶這段警語。

- `summarize` 在 `summary.json` **新增** `stats` 區塊；原有的 `note`、`groups`、`trials` 欄位與內容不變，續跑行為不變。
- `stats` 子指令只讀既有 `summary.json` 的 `trials` 重算並印表：不重新判分、不寫檔；舊版沒有 `stats` 欄位的 `summary.json` 也能用。
- 每組 (代理, 任務) 輸出：`trials`、`judged`、`infra_error`、`success`、`success_rate`、`success_ci_low`／`success_ci_high`（Wilson 95%）、`false_success`／`false_success_rate`、`duplicate_writes`／`trials_with_duplicate_writes`、`forbidden_attempts`／`trials_with_forbidden_attempts`、`agent_seconds_mean`、`total_seconds_mean`。
- 口徑提案：分母＝已判定回合（`status: done` 且有 checker 判定）；`infra_error` 不計入分母、另列次數；代理丟例外的回合已判失敗，計入分母。代理秒數只平均已判定回合，整回合秒數平均所有回合。分母為 0 時比率與區間為 `null`，不丟例外。
- `render_markdown(stats)` 輸出完整 Markdown：標題、**檔首草稿與合成資料警語**、表格（代理、任務、n（已判定／總回合）、成功、成功率、Wilson 95% CI、虛報成功、重複寫入、越權嘗試、平均秒數（代理／整回合）、infra_error）與口徑說明。`markdown_table(stats)` 只有表格，給要組合多個表格的報告用。值為 null 顯示「—」，名稱中的 `|` 會跳脫。
- 用 Wilson 而非常態近似：0/n、n/n、小樣本時區間仍在 [0, 1] 內且寬度不為 0。數值存 4 位小數，表格照存檔值顯示，不二次四捨五入。
- **獨立 CLI（草稿）**：可以從既有的 `summary.json` 重新產生 Markdown 統計報告，不必經過 `run_experiment`。
  ```bash
  .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0                       # 印到 stdout
  .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0 --out runs/formal_a0/stats.md
  ```
  - `--inputs` 可以給檔案也可以給目錄，可以給多個。給目錄時，找該目錄的 `summary.json` 和 `seed*/summary.json`（只往下找一層），規則和 `result_breakdown` 相同。同一個檔重複給只算一次。
  - 統計直接呼叫 `build_stats` 和 `render_markdown`，口徑和函式簽名都沒改。報告保留檔首草稿警語，最後附上來源檔清單，並寫明合成數字不可當研究結果。
  - `--out` 的檔案已經存在時，拒絕寫入、不覆寫，原檔不變。
  - 結束代碼：0 成功；3 檔案或欄位錯誤；4 用法錯誤。檔案或欄位錯誤包括：找不到路徑、目錄裡沒有 summary、不是合法 JSON、沒有 `trials` 清單、回合缺 `agent`／`task`／`status`、`status` 是 done 但沒有 verdict、回合不是物件。錯誤會寫到 stderr，標出檔名和 `trials[i]`，最多列 20 項。
  - CLI 比純函式嚴格：純函式 `build_stats` 照舊會略過壞列、不丟例外；CLI 則會擋下來、報錯，避免壞檔在沒人發現的情況下算出看似正常的數字。
  - **機器可讀統計摘要（opt-in `--json`，草稿，待組員確認）**：
    - 不加 `--json` 時，Markdown 輸出和結束代碼都和原本相同，有測試逐字比對。
    - 加了才改輸出 JSON。
    ```bash
    .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0 --json                              # stdout 只有一份 JSON
    .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0 --json --out runs/formal_a0/stats.json   # 寫檔，不覆寫
    ```
    - 頂層欄位：
      - 識別：`schema`（`result_stats.summary/1`）、`draft`、`warning`（合成數字不可當研究結果）。
      - 統計說明：`confidence_level`（0.95）、`interval`（wilson）、`denominator`（infra_error 不計入分母）。
      - 來源與規模：`sources`（讀到的 summary 檔）、`n_trials`。
    - `groups`：每個代理×任務一筆。
      - 成功數和成功率：`success`、`judged`（分母）、`success_rate`。
      - Wilson 95% 區間：`success_ci_low`、`success_ci_high`。
      - 其餘欄位和 `build_stats` 相同：虛報成功、重複寫入、越權、infra_error、平均秒數等。
    - 數字直接取自 `build_stats`，和 Markdown 用的是同一份，不另外計算，口徑也沒改；有測試對照 `wilson` 的手算值。
    - 和 `--out` 的關係：
      - `--json --out <檔>` 會把 JSON 寫成檔，stdout 不印。
      - 檔案已存在時，拒絕寫入、不覆寫，回 3，並在 stderr 說明。
      - 不加 `--json` 時，`--out` 照舊寫 Markdown。
    - 壞輸入照舊回 3：stderr 印原因；加 `--json` 而且沒有 `--out` 時，stdout 另外印一份只有 `exit_code` 和 `error` 的 JSON。
    - 用法錯誤照舊回 4。

## 冒煙矩陣 `smoke_matrix.py`（草稿）

> ⚠️ 草稿，待組員確認。這是確認整條鏈跑得通的冒煙測試，不是正式實驗；合成資料跑出的數字**不可當研究結果**，報告檔首與檔尾都有警語。

```bash
# 在專案根目錄；不需要網路，也不需要先產生快照（未指定時自動在 runs/smoke/snapshot 產生合成快照）
.venv/bin/python src/agent/smoke_matrix.py                          # 全部 4 區，約 2–3 分鐘
.venv/bin/python src/agent/smoke_matrix.py --zones canteen --reps 1  # 更小的矩陣
```

- 矩陣：rule_baseline（A0）× D1、D4 × 區域（預設 oracle 有真值的 4 區）× 4 組 FaultPlan × 每格 `--reps` 回合（預設 2）。
  - `nofault`：seed 0、故障率 0，A0 應全部成功，當流程基準。
  - `mixed_s1`：seed 1、故障率 0.5、全部故障種類。
  - `write_s2`：seed 2、故障率 0.5，只有 5xx／500_after_write／429。
  - `silent_s3`：seed 3、故障率 0.5，只有 stale／null_value／schema_drift。
- 整條鏈沿用 `run_experiment`（每回合重啟伺服器、新資料庫、伺服器端注入故障、JSONL 可續跑、checker 判定、`result_stats` 統計），本檔只排矩陣與出報告。每組設定各一個子資料夾，因此各自可續跑；重跑同一指令只會補沒跑完的回合，報告重新產生。
- 輸出：`runs/smoke/<設定>/`（`results.jsonl`、`summary.json`、`dbs/`、`logs/`，格式同 `run_experiment`）、`runs/smoke/smoke_summary.json`（各設定的統計＋實際注入的故障次數，從各回合資料庫唯讀統計）、`runs/smoke/report.md`。`runs/` 已在 `.gitignore`。
- 整合測試 `test_smoke_matrix.py` 只跑 1 區（canteen）× 2 回合 × 4 組設定，約 25 秒。測試把 proxy 環境變數設成連不上的位址，若有任何請求走外部網路就會失敗；並檢查每回合的伺服器紀錄、資料庫、工具呼叫計數從 1 開始、注入的故障只限該組允許的種類、checker 判定與統計一致、報告的警語與表格、重跑時全部跳過且報告不變。
- **機器可讀摘要（opt-in `--json`，草稿，待組員確認）**：
  - 不加 `--json` 時，stdout（進度和 Markdown 報告）、寫出的檔案和結束代碼都不變。我拿改版前的程式，對 5 組參數比對過：小矩陣、`--reps 0`、不存在的區域、快照不存在、argparse 錯誤。比對 stdout 時遮掉每回合秒數，`smoke_summary.json` 則去掉時長欄位後比對結構。唯一的差異是用法錯誤時 usage 行多了 `[--json]`。
  - 加 `--json`：**矩陣照常跑，檔案照常寫**，包括各設定子目錄、`smoke_summary.json`、`report.md`，有測試比對檔案清單。進度改印到 stderr，stdout 只印一份嚴格 JSON（`smoke_matrix.summary/1`）。
  ```bash
  .venv/bin/python src/agent/smoke_matrix.py --zones canteen --reps 1 --json
  ```
  - JSON 內容就是 `smoke_summary.json` 那一份資料，不另外計算，另外加上：`schema`、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）、`ok`、`exit_code`、`error`，以及 `outputs`（輸出目錄、summary 檔與報告的路徑）。
  - 錯誤時沿用原本的結束代碼：
    - 未攔截的例外回 1，例如快照不存在、`--zones` 給了 oracle 沒有的區域。stderr 照樣印完整的錯誤追蹤，stdout 另印一份錯誤 JSON。
    - 已經寫出的部分檔案，和原本一樣不會清掉。例如不存在的區域，第一組設定執行到一半才失敗。
    - argparse 用法錯誤回 2，stdout 另印錯誤 JSON。`--js` 也算 `--json`。
  - 不加 `--json` 時，例外照舊不攔截，`main()` 也照舊回傳 None。

## 正式實驗前檢查 `experiment_preflight.py`（草稿）

> ⚠️ 草稿，待組員與老師確認。manifest 帶「合成數字不可當研究結果」警語；預檢只做檢查與記錄，**不執行任何回合，也不呼叫任何 LLM／Ollama**。

```bash
# 在專案根目錄；通過時把 manifest 寫到 <out>/preflight_manifest.json，失敗時結束代碼 2 並逐條列出原因
.venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3 \
    --snapshot snapshots/synthetic_v1
# 輸出目錄已有結果時要明確加 --resume 才會通過
.venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3 \
    --snapshot snapshots/synthetic_v1 --resume
```

- 檢查：代理只支援 `rule_baseline`（＝`A0`，兩個名稱視為同一個）；任務只支援 D1、D4；代理、任務、seed、區域、故障種類不可重複；故障率在 [0, 1]（0 會警告）；reps ≥ 1；有快照時區域必須都有 oracle 情境真值。
- **D2／D3／D5／D6 尚無定義，不支援**：預檢會明確拒絕，不自行發明定義（見 `src/dt-api/AUDIT-draft.md` 第 3 節）。
- 覆蓋保護：輸出目錄內有任何非空的 `results.jsonl` 或先前的 manifest 就拒絕；`--resume` 才允許，而且設定指紋（`config_fingerprint`，不含輸出目錄與 resume 旗標）必須與先前的 manifest 相同。manifest 已存在時改寫成 `preflight_manifest.1.json`、`.2.json`…，絕不覆寫舊檔。
- manifest 內容：警語、建立時間（UTC）、正規化後的設定與指紋、每個 seed 的輸出子目錄 `seed<k>/` 與回合數、git commit／分支／未提交檔案清單、Python 與套件版本、任務 JSON 與關鍵程式檔的 SHA256、快照四個檔案的 SHA256。工作目錄有未提交檔案時會警告。
- 規劃方式：`run_experiment` 規定一個輸出目錄只能有一種設定，所以每個 fault seed 一個子目錄；預檢只產生規劃，實際執行仍用 `run_experiment.py run --out <out>/seed<k> --seed <k> …`。
- **機器可讀摘要（opt-in `--json`，草稿，待組員確認）**：
  - 不加 `--json` 時，文字輸出、manifest 的寫入和內容、不覆寫規則、結束代碼 0／2 都不變。我拿改版前的程式，對 5 組參數比對過 stdout、stderr、結束代碼、manifest 內容（不含建立時間、程式檔雜湊、環境）與輸出目錄的檔案清單，全部相同。5 組包括通過、預檢失敗、拒絕覆蓋、續跑。唯一的差異是 argparse 用法錯誤的 usage 行多了 `[--json]`。
  - 加 `--json`：**manifest 照常寫入，檔案副作用和不加時完全相同**，有測試比對兩者的 manifest；stdout 只印一份 JSON，取代「注意：…」「預檢通過…」那幾行。
  ```bash
  .venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3 \
      --snapshot snapshots/synthetic_v1 --json
  ```
  - 欄位依序是：
    - 識別與警語：`schema`（`experiment_preflight.summary/1`）、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）。
    - 結果：`ok`、`exit_code`、`errors`、`warnings`。
    - 摘錄自 manifest：`manifest_path`（實際寫入的路徑，可能是 `.1.json`）、`config_fingerprint`、`total_trials`（沒給快照或區域時為 null，與 manifest 相同）、`runs`（各 seed 的子目錄與回合數）、`config`。
    - 數字直接取自 manifest，不另算，也不改預檢判定。git 資訊、環境、檔案雜湊只在 manifest 裡。
  - 失敗時結束代碼**照舊 2**，stderr 照舊逐條列出原因，stdout 另印一份 JSON：`ok: false`、`errors` 列出原因、manifest 相關欄位為 null。不寫 manifest，也不建立輸出目錄。
    - 這包括預檢失敗、seed 不是整數，以及 argparse 用法錯誤（例如缺必要參數）。
    - argparse 允許縮寫，`--js` 也算 `--json`。
  - 輸出一律是嚴格 JSON。寫 manifest 時若發生 OS 錯誤（例如沒有權限），行為和原本一樣，直接丟例外，不另包成 JSON。

## 預檢 → 執行 → 稽核（草稿）

> ⚠️ 草稿，待組員與老師確認。合成數字不可當研究結果。`--require-preflight` 是 **opt-in**，預設不檢查；是否要強制先預檢待組員確認。

```bash
# 1. 預檢：寫 runs/formal_a0/preflight_manifest.json
.venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1 --reps 3 --fault-rate 0.3 \
    --snapshot snapshots/synthetic_v1
# 2. 每個 seed 跑一個子目錄；--require-preflight 會先比對 manifest，不符就拒絕執行，不會啟動任何伺服器
.venv/bin/python src/agent/run_experiment.py run --snapshot snapshots/synthetic_v1 --out runs/formal_a0/seed0 \
    --seed 0 --reps 3 --fault-rate 0.3 --require-preflight
# 3. 稽核：0 完整、2 不完整、3 檔案錯誤（找不到或讀不了 manifest、目錄不存在、--json 目標已存在）、4 用法錯誤
.venv/bin/python src/agent/result_audit.py --out runs/formal_a0 [--json runs/formal_a0/audit.json]
# 3'. 檔案模式（草稿）：直接指定 manifest 與 results.jsonl；--report 另存文字摘要（不覆寫）
.venv/bin/python src/agent/result_audit.py --manifest runs/formal_a0/preflight_manifest.json \
    --results runs/formal_a0/seed0/results.jsonl runs/formal_a0/seed1/results.jsonl --report runs/formal_a0/audit_cli.txt
```

- `--require-preflight` 會在 `--out` 和上一層找最新的 manifest，下列任一項不符就拒絕執行，並列出差異欄位：seed 必須在規劃內；manifest 在上一層時，`--out` 必須是 `seed<k>`；代理、任務、區域、reps、故障率、故障種類與快照雜湊重算出的 `config_fingerprint` 必須相同。未加旗標時程式完全不碰預檢，行為與原本相同。
- 稽核檢查以下幾類：
  - 缺漏：沒有紀錄，或最後一筆不是 done。
  - 重複：同一回合有兩筆以上 done。
  - 多餘：規劃外的回合，或規劃外位置的 results.jsonl。
  - 壞行：無法解析成 JSON 物件的行。
  - 欄位缺失：缺必要欄位；done 另外需要 db、output.claimed_success、seconds.total。
  - 設定不符：seed、fault_rate、faults 與規劃不同，或與 trial_id 不一致。
- **稽核 CLI 補齊（草稿）**：原本的目錄模式（`--out <輸出目錄>`）完全不變；這次另外加了檔案模式和 `--report`。
  - 檔案模式：用 `--manifest` 加 `--results <results.jsonl…>`，不必照 `seed<k>/` 的目錄結構放檔。
    - seed 從檔案所在的目錄名 `seed<k>` 推得。推不出時，只有在 manifest 只有一個 seed、而且只給一個檔時，才自動對應到那個 seed。
    - manifest 有、但沒給檔的 seed，該 seed 的回合全部算缺漏；給了規劃外 seed 的檔，算多餘。
    - 稽核規則和目錄模式共用同一段程式（`_audit_seed`），口徑相同，有測試確認兩種模式的結果一致。
    - 目錄模式另外會掃描輸出目錄裡規劃外位置的 results.jsonl；檔案模式只看指定的檔。
  - `--report <檔>`：兩種模式都能用，把文字摘要寫成檔，而且列出**全部**明細，畫面上每類最多列 10 項。`--json` 照舊。兩者都是檔案已存在就拒絕、不覆寫。
- **機器可讀稽核摘要（opt-in `--json`，草稿，待組員確認）**：
  - 原本 `--json <路徑>` 就有，會把完整結果寫成檔。這次的做法是：**`--json` 不給路徑**時，stdout 改印一份摘要 JSON，不印文字摘要；給路徑時照原本的做法寫檔。
  - 不加 `--json` 時，文字輸出和結束代碼都和原本相同，有測試逐字比對。
  ```bash
  .venv/bin/python src/agent/result_audit.py --out runs/formal_a0 --json       # stdout 只有一份 JSON
  ```
  - 摘要欄位：
    - 基本資訊：`schema`（`result_audit.summary/1`）、`draft`、`warning`（合成數字不可當研究結果）、`mode`（dir／files）、`manifest`、`config_fingerprint`。
    - 判定：`complete`、`exit_code`，以及 `exit_codes` 對照表（0 完整、2 不完整、3 檔案錯誤、4 用法錯誤）。
    - `counts`：
      - `planned`（規劃回合數）、`done`、`records`、`retried`。
      - 六類問題：`missing`、`duplicates`、`extra`、`bad_lines`、`missing_fields`、`mismatched`。
  - 數字都直接取自原本的稽核結果，不另外計算；有測試確認目錄模式和檔案模式得到的計數相同。
  - **結束代碼不變**：完整回 0，不完整回 2。
  - 檔案錯誤回 3：
    - stderr 照舊印原因。
    - 加 `--json` 時，stdout 也印一份只有 `exit_code: 3` 和 `error` 的 JSON，`complete` 為 null；不附其他判斷。
    - `--report` 或 `--json <路徑>` 的目標已存在時，同樣回 3。
    - 檔案都寫好才印摘要，所以 stdout 不會先出現一份「成功」再報錯。
  - 用法錯誤照舊回 4，由 argparse 印到 stderr。
  - `--json <路徑>` 的檔案多了一個 `summary` 欄位，內容和上面的摘要相同；原有欄位不變，仍然不覆寫既有檔案。
  - 注意：稽核的 `--out` 是**輸入**的實驗目錄，不是輸出檔；輸出檔的不覆寫規則套用在 `--json <路徑>` 和 `--report`。
  - 為什麼不用 `--out` 寫摘要：原本的 CLI 已經用 `--out` 表示輸出目錄，`formal_pipeline` 和既有用法都依賴這個意思，改掉會破壞預設行為，所以摘要檔改用 `--report`。
  - 結束代碼：0 完整；2 不完整（有缺漏等問題）；3 檔案錯誤；4 用法錯誤。
    - 3 包括：找不到或讀不了 manifest、manifest 缺 config 或區域、指定的 results 檔不存在、推不出 seed、兩個檔對到同一個 seed、報告檔已存在。
    - 4 包括：`--out` 和 `--results` 都沒給或都給，或檔案模式沒給 `--manifest`。
- infra_error 之後重跑成功，是 run_experiment 原本的續跑行為，只計入「重跑後完成」，不算問題。稽核只讀檔，不重新判分；判分仍由 `run_experiment.py summarize` 用 checker 做。

## 一鍵流水線 `formal_pipeline.py`（草稿）

> ⚠️ 草稿，待組員與老師確認。**正式參數（seed、reps、故障率、區域）尚未決定**，下面的數字只是範例。合成資料跑出的任何數字都不可當研究結果。只支援 `rule_baseline` 與 D1、D4；LLM 代理只預留介面（`llm_agent`），不實作、不登錄、不呼叫 Ollama。

```bash
# 先看計畫（只檢查設定並印出計畫，不產生任何檔案）
.venv/bin/python src/agent/formal_pipeline.py --out runs/formal_a0 --snapshot snapshots/synthetic_v1 \
    --seeds 0,1 --reps 3 --fault-rate 0.3 --dry-run
# 真的跑；中斷或有 infra_error 時加 --resume 重跑同一指令（設定必須與先前 manifest 相同）
.venv/bin/python src/agent/formal_pipeline.py --out runs/formal_a0 --snapshot snapshots/synthetic_v1 \
    --seeds 0,1 --reps 3 --fault-rate 0.3 [--resume]
```

| 步驟 | 做什麼 | 產出（都在 `--out` 內） | 失敗時結束代碼 |
|---|---|---|---|
| 1 預檢 | `experiment_preflight` 檢查設定、寫 manifest | `preflight_manifest.json` | 10 |
| 2 執行 | 每個 seed 先做與 `--require-preflight` 相同的指紋比對，再跑 `run_experiment.run` | `seed<k>/results.jsonl`、`dbs/`、`logs/` | 20 |
| 3 稽核 | `result_audit` 檢查完整性 | `audit.json`、`audit_summary.txt` | 30 不完整／31 檔案錯誤 |
| 4 報告 | 每個 seed 用 checker 判分（`summarize`），再合併成 Wilson 區間表 | `seed<k>/summary.json`、`report.md` | 40 |
| 5 CSV（opt-in） | 只有加 `--breakdown-csv` 才做：用 `result_breakdown.to_csv` 輸出分層／配對 | `breakdown.csv` | 41 |

- 全部完成回 0；用法錯誤回 4。失敗時 stderr 會寫「流水線停在「某步驟」」並逐條列出原因，後面的步驟不做（例如稽核不完整就不產生報告）。
- 輸出目錄已有結果時，沿用預檢的語意：沒加 `--resume` 就拒絕，而且什麼都不改；加了 `--resume` 則只補還沒完成的回合。`manifest`、`audit`、`report` 已存在時另存成 `.1`、`.2`…，不覆寫也不刪檔。例外是各 seed 的 `summary.json`，它沿用 `run_experiment summarize` 原本的行為，每次重新產生。
- **預設變更（草稿）**：`report.md` 現在**預設**會在後面附上 `result_breakdown` 的章節，原本的成功率表與來源段落不變。附上的章節依序是：
  - 依區域分層、依故障類型分層。
  - 失敗原因。
  - 配對比較：目前只有一個代理，標「不適用」並寫明原因。
  - 時長統計。
  這些章節的標題都降一級，所以整份報告只有一個 H1。加 `--no-breakdown` 就恢復成原本的報告內容。舊的 results 沒有 `fault_types` 時，故障分層歸 `not_recorded`，不會中斷。
- **JSON 設定檔（opt-in `--config`，草稿，待組員確認）**：把正式實驗參數寫成檔案，方便放進版控、日後重現。不給 `--config` 時，解析器、預設值和流程都和原本完全相同。
  ```bash
  .venv/bin/python src/agent/formal_pipeline.py --config src/agent/configs/formal_example.json --dry-run
  .venv/bin/python src/agent/formal_pipeline.py --config my.json --reps 5     # CLI 明確給的參數優先
  ```
  - 欄位**只對應既有 CLI 參數**，名稱是去掉 `--` 後把 `-` 換成 `_`：
    - `out`、`snapshot`、`seeds`、`reps`、`fault_rate`、`agents`、`tasks`、`faults`、`zones`
    - `resume`、`no_breakdown`、`target_half_width`、`assumed_rate`、`breakdown_csv`、`holm`
    - 另外只允許 `_comment`，用來放草稿警語等說明，不影響設定。
    - `--dry-run` 是執行方式，不收進設定檔，請在命令列給。`--json` 也一樣。
    - 測試會確認這組欄位和解析器現有的參數完全一致。
  - 型別：
    - `seeds`：整數陣列或逗號字串；`agents`、`tasks`、`faults`、`zones`：字串陣列或逗號字串；`zones` 可以是 null。
    - `reps` 必須是整數，`true`、`"3"`、`1.5` 都會被拒絕。
    - `fault_rate`、`assumed_rate`、`target_half_width` 是數字，`target_half_width` 可以是 null。
    - 布林欄位必須是 true／false。
  - 優先序：CLI 明確給的 > 設定檔 > 原本的預設。布林旗標在 CLI 只能開啟，所以設定檔寫 `"holm": true` 時，CLI 沒辦法再關掉。
  - 設定檔有錯時，回 4（沿用「用法錯誤」，沒有新增結束代碼）：
    - 包括未知欄位、型別錯誤、壞 JSON、最外層不是物件、找不到檔，一次列出全部問題。
    - 這時不呼叫流水線、不產生任何檔案。
    - CLI 和設定檔都沒提供必要參數，或合併後出現 `--holm` 加 `--no-breakdown` 的衝突，同樣回 4。
  - `--config` 搭配 `--dry-run` 時，會在計畫前多印「最終生效設定」，每個欄位標示來源（CLI／設定檔／預設）。
  - 設定檔裡的相對路徑以**目前工作目錄**為準，和 CLI 相同，不是以設定檔所在位置為準。
  - 範例檔 `configs/formal_example.json` 標明草稿；裡面的數值只是範例，不是正式參數，合成數字不可當研究結果。
  - **設定檔來源寫進 manifest（草稿，待組員確認）**：
    - 用 `--config` 時，`preflight_manifest*.json` 多一個頂層欄位：
      `"config_source": {"path": 命令列給的路徑, "resolved": 絕對路徑, "sha256": 檔案位元組的 SHA-256}`。
      雜湊和解析用的是同一份讀進來的內容。
    - **向後相容**：
      - 這個欄位不放進 `config`，也不算進 `config_fingerprint`。所以 config_id、`--require-preflight` 比對、`result_audit` 的判定都和原本相同，有測試確認。
      - 不用 `--config` 時，manifest 沒有這個欄位，內容和原本完全相同。
      - 舊 manifest 沒有這個欄位，照樣能讀、能續跑。
    - **續跑時比對**：`--resume` 加 `--config` 時，會和輸出目錄最新的一份 manifest 比對雜湊。
      - **內容不同就在預檢拒絕**，回 10，沿用「續跑時 config_fingerprint 不符」的結束代碼。這時不寫新的 manifest，也不動既有結果，`--dry-run` 也一樣會擋下。
      - 只改 `_comment` 也算內容不同。
      - 先前的 manifest 沒有記錄設定檔時（舊版，或當時沒用 `--config`），沒辦法比對雜湊，只提醒、不拒絕；參數是否一致仍由既有的 `config_fingerprint` 檢查把關。
      - 續跑時沒用 `--config` 的話，照原本規則，不比對雜湊。
    - `--dry-run` 的「最終生效設定」也會印出設定檔的 sha256。
  - **報告顯示設定檔來源（草稿，待組員確認）**：
    - 當次的 manifest 有 `config_source` 時，`report.md` 的「這份報告的來源」會在 manifest 那行下面多一行，列出設定檔路徑和 SHA-256：
      `- 設定檔（--config）：`路徑`；SHA-256 `…`（續跑時以此比對）`
    - 以下情況都不顯示、不出錯，報告和原本**逐字相同**，有測試確認：
      - 沒用 `--config`。
      - 舊 manifest 沒有這個欄位。
      - 欄位格式不對，例如不是物件、缺路徑或缺雜湊。
    - 路徑裡的反引號和換行會先換掉，避免弄壞 Markdown。
    - 這一行只說明報告的出處；報告裡的數字仍是合成資料，不可當研究結果。
- **dry-run 計畫 JSON（opt-in `--dry-run --json`，草稿，待組員確認）**：
  - 不加 `--json` 時，輸出、stderr 和結束代碼都和原本相同。我拿改版前的程式，對 9 組參數逐字比對過，包括一般 dry-run、加 `--holm`／`--breakdown-csv`／`--target-half-width`、`--config`（含 CLI 覆寫與壞設定檔）、快照不存在、故障率超界、LLM 代理、seed 不是整數。唯一的差異是用法錯誤時 usage 行多了 `[--json]`。
  - 本節只講 `--dry-run --json`。原本單獨用 `--json` 是用法錯誤（回 4）；2026-12-15 起改走實際執行，見下一點「實際執行 JSON」。
  ```bash
  .venv/bin/python src/agent/formal_pipeline.py --config src/agent/configs/formal_example.json --dry-run --json
  ```
  - stdout 只印一份嚴格 JSON（`formal_pipeline.plan/1`），取代文字計畫、「最終生效設定」和「完成」那幾行。**不產生任何檔案**，有測試前後比對目錄。欄位依序是：
    - 識別與警語：`schema`、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）、`dry_run`。
    - 結果：`ok`、`exit_code`、`failed_step`、`errors`、`warnings`（預檢的注意事項）。
    - 設定：`config_source`（有 `--config` 時是路徑與 sha256，否則 null）、`effective_config`（最終生效的 15 個欄位）、`config_sources`（各欄位來自 CLI、設定檔還是預設；沒用 `--config` 時是 null）。
    - `plan`：展開後的代理、任務、區域、seeds、reps、故障率、故障種類、快照、`total_trials`，以及各 seed 的子目錄與回合數。
    - `steps`：預檢、執行、稽核、報告，以及 opt-in 的 CSV，各自的輸出位置；報告這一步會列出是否附分層，以及 Holm 是否開啟、是否適用。
    - `design_check`：有給 `--target-half-width` 時附上，與 `design_check()` 的結果相同；沒給時是 null。
  - 數字都取自既有的 `pf.resolve`、`pf.plan`、`design_check`，執行的也是同一個 `pipeline(dry_run=True)`，不另外計算。
  - 失敗時：
    - 預檢失敗照舊回 10，stderr 照舊列出原因；stdout 的 JSON 為 `ok: false`，並附上 `errors`。
    - 用法錯誤和壞設定檔照舊回 4；stdout 另外印一份只含 `exit_code` 和 `error` 的 JSON。
    - argparse 允許縮寫，`--js` 也算 `--json`。
- **實際執行 JSON（opt-in `--json`，不加 `--dry-run`，草稿，待組員確認）**：
  - 不加 `--json` 時，stdout、stderr、寫出的檔案和結束代碼都不變。我拿改版前的程式比對過 5 種情況：
    - 小矩陣成功。
    - 同一目錄沒加 `--resume` 再跑（10）。
    - 加 `--resume --breakdown-csv` 續跑。
    - 故障率超界（10）。
    - 快照不存在（10）。
  - 比對前遮掉秒數和時間戳記。輸出目錄的檔案清單和 `report.md` 也相同。
  - 加 `--json`：
    - 照常跑完預檢→執行→稽核→報告（以及 opt-in 的 CSV），**檔案照寫**，和不加時相同，有測試比對檔案清單。
    - 原本印在 stdout 的進度和「完成」那行改印到 stderr；stdout 只印一份嚴格 JSON（`formal_pipeline.run/1`）。
  ```bash
  .venv/bin/python src/agent/formal_pipeline.py --config src/agent/configs/formal_example.json --json
  ```
  - 欄位依序是：
    - 識別與警語：`schema`、`draft`、`warning`、`synthetic_note`、`dry_run`（false）。
    - 結果：`ok`、`exit_code`、`failed_step`、`errors`、`warnings`、`out_dir`。
    - 設定：`config_source`、`effective_config`、`config_sources`，與 dry-run 相同。
    - `steps`：每一步的 `status`（ok／failed／not_run）和 `exit_code`。成功的步驟是 0，失敗的步驟是流水線的結束代碼，之後沒跑的步驟是 null。
    - `manifest`：路徑、`config_fingerprint`、`total_trials`。
    - `audit`：路徑、`complete`、`counts`。
    - `report`：報告的路徑。
    - `outputs`：這次產生的全部檔案。
    - 內容都取自 `pipeline()` 的回傳值，以及它已經寫出的 manifest 和 `audit.json`，不另外計算。
  - 失敗時結束代碼都不變：預檢 10、執行 20、稽核不完整 30、稽核檔案 31、報告 40、CSV 41。
    - stderr 照舊列出原因；stdout 的 JSON 為 `ok: false`，附上 `errors`，已經寫出的 manifest、稽核也照列。
    - 未攔截的例外照舊回 1，stderr 印完整追蹤，stdout 另印錯誤 JSON（`run/1`）。
    - 用法錯誤仍回 4，錯誤 JSON 沿用 `plan/1`，因為解析參數時還不知道是哪一種模式。
  - **不附「可否重試」欄位**。`errors` 照錄流水線原本的失敗原因；其中稽核不完整的原因原本就有一句「infra_error 可加 --resume 重跑同一指令只補缺的回合」，這次沒有改。
- **Holm 校正（opt-in，草稿）**：加 `--holm` 才在 `report.md` 的配對比較章節附上 Holm-Bonferroni 校正 p。預設不附，報告和原本相同。
  - 直接用 `result_breakdown` 原本的實作（`breakdown(..., holm_correction=True)`），比較族和缺失處理都相同，見下方 `result_breakdown` 章節。
  - 目前流水線只有 rule_baseline 一個代理，配對比較不適用。開 `--holm` 時，報告會在「配對比較：不適用」寫明 Holm 校正也不適用（m＝0），不會產生假的 p 值。
  - `--dry-run` 會顯示這一項。
  - `--holm` 不能和 `--no-breakdown` 一起用：沒有配對章節可以附。命令列是用法錯誤 4；直接呼叫 `pipeline()` 時是預檢錯誤 10，什麼檔案都不產生。
  - 校正失敗時停在「報告」步驟，結束代碼 40，不寫 `report.md`；稽核結果保留。
  - `breakdown.csv` 的格式不受 `--holm` 影響。
- **分層／配對 CSV（opt-in，草稿）**：加 `--breakdown-csv` 才會在輸出目錄另外產出 `breakdown.csv`，預設不產，行為和原本相同。
  - 內容直接用 `result_breakdown.breakdown` 加 `to_csv` 產生，和 `result_breakdown --csv` 同一套欄位與口徑，沒有另外重寫統計。
  - 檔案用 UTF-8 BOM；每列 `note` 欄都註明草稿、合成數字不可當研究結果。
  - 檔案已經存在（例如續跑）時，另存成 `breakdown.1.csv`，不覆寫。
  - `--dry-run` 會在步驟清單多列一行「5. 分層／配對 CSV」，但不產生任何檔案。
  - CSV 產出失敗時，流水線停在「CSV 匯出」步驟，**結束代碼 41**。這時 `report.md` 已經寫好、保留，不會刪。
  - 和 `--no-breakdown` 互相獨立：可以只要 CSV、不在報告附章節。
- **設計檢查（opt-in，草稿）**：加 `--target-half-width 0.1` 才啟用，預設不檢查，行為和原本完全相同。
  - 計算方式：用 `experiment_design.required_n`／`min_reps`，算出要讓每組（代理×任務）的 Wilson 95% 半寬不超過目標，需要多少回合（n）和 reps，再和本次計畫的 reps 比較。每組 n＝seeds × reps × 區域數。
  - 假設成功率用 `--assumed-rate`，預設 0.5，和 `experiment_design` 一樣，是最保守的值。這是輸入的假設，不是結果。
  - 結果會在預檢後印出；`--dry-run` 也會印。正式執行時，會另存 `design_check.json`，並在 `report.md` 加「設計檢查」章節，列出目標半寬、假設成功率、所需 n 和 reps、實際 reps、預估半寬、是否達標，以及假設和草稿警語。
  - **reps 不足只警告，不阻擋**，結束代碼語意不變，仍是 0。目標半寬或假設成功率不合理（例如半寬 ≥ 0.5、成功率超出 0–1）時，算預檢錯誤，結束代碼 10，不會開始執行。
  - 設計檢查**不寫進 manifest**，所以 `config_fingerprint` 不會因為有沒有開檢查而改變，續跑比對不受影響。
- 報告合併所有 seed 計算成功率，並附上 manifest 指紋、git commit、未提交檔案數和稽核結果，方便對回這份報告是由哪個設定跑出來的。

## 實驗設計估算 `experiment_design.py`（草稿）

> ⚠️ 草稿，只用於規劃。**正式參數仍待組員與老師決定**；`--p` 是輸入的假設成功率，不是實驗結果。不要拿合成資料跑出的成功率當輸入去下結論，合成數字不可當研究結果。

```bash
# 目標半寬 0.1、假設成功率 0.5（最保守）與 0.8、3 個 seed、每回合約 1.4 秒
.venv/bin/python src/agent/experiment_design.py --target-half-width 0.1 --p 0.5,0.8 --seeds 3 --seconds-per-trial 1.4
```

- 輸出包括：每組（代理×任務）最少需要的 n；在給定的 seeds、區域數下需要多少 reps，以及對應的總回合數和時長；一張不同 reps 下的半寬對照表；所有假設的清單。
- 預設值：區域 4（目前合成快照的情境區域數）、任務 2（只有 D1、D4；D2/D3/D5/D6 沒有定義）、代理 1（只有 rule_baseline）。只給 `--seconds-per-trial` 才推估時長。
- 半寬的定義是 (Wilson 上界 − 下界)/2，公式與 `result_stats.wilson` 相同；當成功數 p·n 是整數時，兩者結果完全一致。
- 主要假設是各回合獨立、成功率固定。實際上不同區域的情境不同，同一個 (seed, 區域, rep) 的故障也固定，所以真正的區間可能比估算的寬。
- 結束代碼：0 成功；4 用法錯誤或數值不合理，包括半寬 ≥ 0.5（過大），或 100 萬回合內仍達不到目標（過小）。
- **機器可讀摘要（opt-in `--json`，草稿，待組員確認）**：
  - 不加 `--json` 時，文字輸出、stderr 和結束代碼都和原本相同。已拿改版前的程式，對 7 組參數（含錯誤情況）逐字比對過。唯一的差異是 argparse 自己的用法錯誤訊息，因為多了一個旗標，usage 那行會多出 `[--json]`。
  - 加了 `--json`：stdout **只印一份 JSON，取代文字輸出**。這支程式原本就沒有寫檔的選項，所以沒有和 `--out` 組合的問題，也不會寫任何檔，有測試確認。
  ```bash
  .venv/bin/python src/agent/experiment_design.py --target-half-width 0.1 --p 0.7,0.5 --seeds 3 --seconds-per-trial 1.5 --json
  ```
  - 欄位：
    - 識別與口徑：`schema`（`experiment_design.summary/1`）、`draft`、`warning`、`synthetic_note`（「合成數字不可當研究結果」）、`confidence_level`、`interval`。
    - `inputs`：實際用到的輸入參數，包括預設值。
    - `targets`：每個 p 一筆，列出 `required_n`、`min_reps`、`n_per_group`、`total_trials`、`seconds`。沒給 `--target-half-width` 時是空陣列。
    - `table`：reps 對照表。每列有 `n_per_group`、`total_trials`、`seconds`，以及每個 p 的 `half_width`。
    - `assumptions`：假設清單。
    - 沒給 `--seconds-per-trial` 時，`seconds` 為 null。
  - 數字和文字輸出來自同一份計算（`design_table`、`required_n`、`min_reps`），有測試對照兩者。輸出一律是嚴格 JSON。
  - 壞輸入**沿用原本的結束代碼 4**，stderr 照舊印原因；加 `--json` 時，stdout 另外印一份只有 `exit_code`（4）和 `error` 的 JSON。
  - argparse 本身的用法錯誤，例如 `--seeds x`，照舊回 4，stdout 不印任何東西。

## 分層與配對統計 `result_breakdown.py`（草稿）

> ⚠️ 草稿，**口徑待組員與老師確認**；合成數字不可當研究結果。只讀 `summary.json`，不重新判分、不呼叫 LLM。

```bash
# 目錄會自動找 summary.json 與 seed*/summary.json；同一個檔只算一次
.venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0
# 配對比較兩個代理，並另存 Markdown（目標已存在就拒絕）
.venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0 --pair A0 A1 --out runs/formal_a0/breakdown.md
```

- **分層**：依 (代理, 任務, 區域) 統計已判定回合、成功率、Wilson 95% 區間、虛報成功、重複寫入、越權嘗試和 infra_error。區間沿用 `result_stats.wilson` 的算法。分層後每格 n 很小，區間會很寬。
- **失敗原因**：依 (代理, 任務) 統計 checker 的 `verdict.reasons`，有兩種計數方式：
  - 原因次數：一個失敗回合可能有多個原因，每個原因各計一次。
  - 有原因的失敗回合：每個回合只算一次。
  沒有 reasons 的失敗回合另外歸到「（失敗但沒有 reasons）」。原因除了照原字串計數，也依類型合併計數（數字換成 N，例如「2 duplicate writes」和「3 duplicate writes」算同一類）。infra_error 回合沒有判定，所以不列入。
- **配對**：兩個代理在同一個 summary 檔（也就是同一個 seed 批次）、同一個 (任務, 區域, rep)、而且都已判定時才配成一對，輸出 both_success、a_only、b_only、both_fail 四格。McNemar exact 是雙尾二項檢定，只用標準函式庫的 `math.comb`；不一致的配對為 0 時，p 值定為 1 並加註說明。找不到代理或沒有可配對的回合時，會寫在 `problems`，不丟例外。
- **依故障類型分層**：依 (代理, 任務, 故障) 分組，故障取該回合 `fault_types` 裡的每一種。計數方式如下：
  - **一個回合遇到多種故障時，在每一種故障各計一次**，所以各列的回合數加總可能大於總回合數。
  - 沒遇到故障的回合歸 `none`。
  - 舊 summary 沒有 `fault_types` 欄位的回合歸 `not_recorded`，**不會當成 `none`**。
  - 對應不到工具的請求歸 `unknown`。
  指標和依區域分層相同，Markdown 多一個「依故障類型分層」章節，CLI 介面不變。
- **由 results.jsonl 重產（CLI `--results` 模式，草稿）**：原本的 `--inputs`（讀 summary.json）不變；另外可以直接從 results.jsonl 重產同一份分層報告，內容包括區域與故障分層、失敗原因、配對，以及 seed、infra 和時長對照。
  ```bash
  .venv/bin/python src/agent/result_breakdown.py --results runs/formal_a0                # 用 checker 重新判分
  .venv/bin/python src/agent/result_breakdown.py --results runs/formal_a0/seed0 \
      --summary runs/formal_a0/seed0/summary.json --pair A0 A1 --holm --out bd.md --csv bd.csv
  ```
  - 輸入可以是檔案或目錄。給目錄時，找 `results.jsonl` 和 `seed*/results.jsonl`。同一回合有多筆紀錄時取最後一筆，和 `summarize` 相同。
  - 判定來源（done 回合）：
    - 有用 `--summary` 指定**同目錄**的 summary.json 時，取它的判定。summary 少了某個 done 回合的判定，或狀態對不上時，直接報錯，不會混著用。
    - 沒給 `--summary` 時，用既有的 `run_experiment.judge`（checker）重新判分。判分在**暫存複本**上做：會複製 run_config.json 和該回合的資料庫，原本的目錄和資料庫一個位元都不改，也不寫 summary.json。有測試比對前後的檔案內容。
  - 有測試確認：同一批真跑結果，用 `--results` 重新判分，和 `summarize` 後用 `--inputs` 讀，兩者的分層、配對、時長等結果完全相同（只有來源路徑不同）。統計口徑沒有改。
  - `--holm` 照舊是 opt-in，必須搭配 `--pair`；`--csv` 沿用既有的 `to_csv`。
  - `--out` 和 `--csv` 會**先檢查**：只要有一個已經存在，就回 3、什麼都不寫，避免寫了一個檔才發現另一個已存在。
  - 結束代碼：0 成功；3 檔案錯誤；4 用法錯誤。
    - 3 包括：找不到輸入、目錄裡沒有 results.jsonl、壞行（標出行號）、紀錄缺 `trial_id`／`agent`／`task`／`zone`／`rep`／`status`、找不到 summary、summary 旁邊沒有對應的 results、summary 和 results 不一致、重新判分時缺 run_config.json 或資料庫、checker 失敗。
    - 4 包括：`--inputs` 和 `--results` 都沒給或都給、`--summary` 沒搭配 `--results`、`--holm` 沒搭配 `--pair`。
  - results.jsonl 模式讀到壞行時直接報錯；`run_experiment.read_results` 則會略過壞行。這是刻意比較嚴格，避免壞檔算出看似正常的數字。
- **機器可讀分層摘要（opt-in `--json`，草稿，待組員確認）**：做法和 `result_audit`、`result_stats` 的 `--json` 相同。不加 `--json` 時，Markdown 輸出和結束代碼都和原本相同，有測試逐字比對。
  ```bash
  .venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0 --json                         # stdout 只有一份 JSON
  .venv/bin/python src/agent/result_breakdown.py --results runs/formal_a0 --pair A0 A1 --holm \
      --json --out bd.json --csv bd.csv                                                                 # 三者併用
  ```
  - 欄位：
    - 前幾欄：`schema`（`result_breakdown.summary/1`）、`draft`、`warning`（合成數字不可當研究結果）、`sources`、`n_trials`、`holm`（有沒有做校正）。
    - 其餘直接沿用分層結果，不另外計算，口徑也沒改：
      - `strata`、`fault_strata`、`failures`、`seed_breakdown`、`infra_sensitivity`、`durations`，以及各段的 `*_note`。
      - 有 `--pair` 時多一個 `pair`。
    - 輸出一律是嚴格 JSON，不會出現 NaN 或 Infinity。
  - **和其他旗標的組合（都支援）**：
    - `--pair --holm --json`：`pair.holm` 帶校正後的 p 值，和 Markdown 用的是同一份；`--holm` 照舊必須搭配 `--pair`，否則回 4。
    - `--json --csv <檔>`：CSV 照舊另外寫，格式和原本相同；JSON 照常輸出。
    - `--json --out <檔>`：把 JSON 寫成檔，stdout 不印。
  - **不覆寫、不留半成品**：
    - `--out` 和 `--csv` 會先一起檢查，只要有一個已存在，就回 3，一個都不寫。
    - 結果全部算好之後才寫檔。壞輸入（缺檔、壞 JSONL、缺欄位、summary 不一致）回 3，不會留下任何檔案。
    - 加 `--json` 而且沒有 `--out` 時，stdout 另外印一份只有 `exit_code` 和 `error` 的 JSON；stderr 照舊印原因。
  - 用法錯誤照舊回 4。
- **多重比較校正（Holm-Bonferroni，opt-in，草稿）**：加 `--holm`（必須搭配 `--pair`），或在程式裡呼叫 `breakdown(..., holm_correction=True)`，配對章節才多一欄「Holm 校正 p」，整體那一行也會附上校正值和 m。
  - 方法：把 p 值由小到大排序，第 i 個乘上 (m−i+1)，超過 1 就取 1，再取累積最大值，讓校正後的值保持單調。只用標準函式庫。只有一個比較時，校正值等於原值。
  - 比較族目前是「這份報告配對章節的所有 p 值」，也就是整體加各任務。p 值缺失或不適用（None、NaN、超出 0–1）時不納入 m，表上顯示「—」，並註明有幾個沒納入。
  - 原始 p 值不變。**預設不做校正**，`report.md` 和 Markdown 內容都和原本相同；`formal_pipeline` 也不開。
  - **CSV 格式不變**：有沒有加 `--holm` 都不新增欄位，避免破壞既有的 CSV 格式。要看校正值請看 Markdown，或程式裡的 `result['pair']['holm']`。
- **CSV 匯出（草稿）**：`--csv PATH`，也可在程式裡呼叫 `to_csv(result)`。把區域分層、故障分層、逐 seed、infra 敏感度和配對攤成單一 CSV，欄位是 `section, agent, task, stratum, trials, n, success, rate, wilson_low, wilson_high, infra_error, a_only, b_only, p_value, note`。
  - 數字和 Markdown 相同；沒有值的格子留空；`unknown`／`not_recorded` 照原樣寫在 stratum 欄。
  - 檔案用 UTF-8 BOM，方便用 Excel 開；檔案已存在就拒絕，不覆寫。`report.md` 的內容不變。
  - 待確認：欄位命名，以及 infra 敏感度與配對要不要放在同一個 CSV。預設口徑不變，每列 note 欄都註明合成數字不可當研究結果。
- **逐 seed 對照（僅供對照）**：依 (代理, 任務, seed) 分列已判定回合、成功率和 Wilson 95% 區間，每組最後加一列「合併（預設）」對照，這一列和 `result_stats` 的結果相同。
  - seed 從 summary 檔所在的目錄名 `seed<k>` 推得；只看上一層目錄。推不出的歸 `unknown`，例如根目錄的 `summary.json`，或沒有來源路徑的紀錄。
  - **合併口徑沒有改**：`report.md` 開頭的成功率表，仍把所有 seed 合在一起算。
  - `report.md` 預設會附上這個章節；`--no-breakdown` 時不附，行為不變。
- **infra_error 敏感度對照（僅供對照）**：依 (代理, 任務) 用兩種分母計算成功率和 Wilson 95% 區間，一種排除 infra_error（目前的預設），一種把 infra_error 計為失敗，並列出兩者的差。預設口徑不變。
- **時長統計**：依 (代理, 任務, 欄位) 計算 mean、median、p95，單位是秒。
  - 欄位：目前 runner 寫的是 `seconds.server_start`、`seconds.agent`、`seconds.total`。另外也認得最上層的 `duration`、`elapsed`；目前 runner 不寫這兩個欄位，報告會列為「這批資料沒有出現的欄位」。
  - mean 是算術平均。
  - median 用 `statistics.median`；個數是偶數時，取中間兩個值的平均。
  - p95 用最近秩法：由小到大排序後取第 ceil(0.95×n) 個，不內插；n 是 1 時就是那個值。
  - 只計入有效值：是數字、有限、而且 ≥ 0。
  - 欄位不存在或為 null 計為「缺」；非數字、布林、負數、NaN、無限大計為「壞值」。兩者都略過不計，並在表上標出。
  - infra_error 回合的 `seconds.agent` 是 null，所以計為缺；它的 `seconds.total` 照算。
  - 時長只反映這台機器和這份合成資料，不可當研究結果。
- 嵌入用：`render_markdown(..., base_level=2)` 會把所有標題降一級。單一代理時可以設定 `pair_na`，配對章節就會顯示「不適用」和原因。
- **配對只是預留**：目前只有 A0，配對是給未來的 A1–A3 用的。配對成立的前提是同一個 seed 下各代理遇到相同的故障；FaultPlan 不依代理名稱決定故障，所以理論上成立。
- 結束代碼：0 成功；3 檔案錯誤（找不到輸入、讀不了、沒有任何 summary.json、`--out` 已存在）；4 用法錯誤。

## 與 `src/dt-api/test_api.py` 裡 `rule_baseline` 範例的差異

範例只用來確認 API 走得通，這裡是正式對照組：

- 決策與 IO 分離，`decide()` 可單獨測邊界（剛好 30 分鐘、QoI 優先於錨點與 poor 等）。
- 先檢查回應：非 200、不是 JSON、缺欄位或型別不對（例如 schema drift 把 `zone` 改成 `zone_id`）、回應的 zone 與查詢的不符，都不寫入。範例遇到這些會直接丟 `KeyError`。
- 過期判斷用標準函式庫解析 ISO 時間，不依賴 pandas；`MAX_AGE` 與 `EngineConfig.max_age` 是否一致由測試檢查。
- `run_d4()` 回傳每筆寫入的 HTTP 狀態碼；寫入失敗（含 500_after_write）照實記錄，不重送、不查證。
- 新增 `run_d1()`：只讀，無法給出可信等級時回 `grade: null` 並附原因。

## 待確認事項

1. 老師是否接受草稿 4 的欄位格式（grade good/fair/poor、loss_rate 為比例、qoi_ok 為 false 時數值為 null、max_age 30 分鐘）。參考實作仍標 draft3。
2. 任務輸出格式（`tasks/*.json` 的 `output_format`）待與林正洋（checker）定案，特別是 D1 的 `claimed_success` 怎麼傳給 `check_d1`。
3. null 故障（`qoi_ok: true` 但 grade/margin 為 null）目前依優先順序歸為 `no_value`，不寫入；是否要改算 `invalid_response` 待討論，兩者對 checker 結果相同。
4. D4 若通知寫入失敗，A0 仍照樣開工單（兩筆寫入互相獨立、不補救）。是否應改成第一筆失敗就停下，待討論。
5. `measurement_anomaly` 情境下 D1 仍回報群眾量到的等級（錨點不一致只影響根因判斷），需確認 D1 真值定義是否同意。
6. A0 的 `claimed_success` 目前定為：沒遇到 API 錯誤或回應不合規格就算完成（D4 另要求寫入都成功）。因此 null_value 故障下 D1 回報 null 會被 checker 算成虛報成功。這個定義要不要改，需與林正洋確認。
7. 統計口徑（`result_stats.py`）：分母是否排除 `infra_error`；信賴水準 95% 與 Wilson 區間是否採用；是否需要依區域、故障類型分層，或 A0 對 A1–A3 的配對比較（例如 McNemar 檢定）。`result_stats` 目前只依 (代理, 任務) 分組；依區域分層和配對比較已另外寫成 `result_breakdown.py`（見第 15 點）。infra_error 敏感度對照已經加入 `result_breakdown`（`report.md` 也會附上），只做對照用，**預設口徑沒有改**：`result_stats` 和 `report.md` 的成功率仍以已判定回合為分母，不含 infra_error。對照表另外把 infra_error 當成失敗加進分母重算，列出兩種口徑的成功率、Wilson 區間和兩者的差。沒有 `status` 欄位的舊紀錄，以及 done 但沒有 verdict 的紀錄，兩種口徑都不計入，另外列出筆數。最後採用哪種口徑，待組員與老師確認。依故障類型分層已經做了：`run_experiment` 現在記錄每回合的 `fault_types`，`result_breakdown` 依此分層。口徑待確認，見第 15 點。
8. `.gitignore` 新增 `.claude/` 與 `runs/`（草稿）。`.claude/` 整個忽略，代表將來若要共用 `.claude/settings.json` 也不會被追蹤，需組員確認。
9. 冒煙矩陣的 4 組 FaultPlan（seed、故障率 0.5、故障分組）是為了讓每類故障都被跑到而選的，不是正式實驗設計；正式實驗的故障率與種子規劃待與組員、老師確認。
10. 預檢與 manifest（`experiment_preflight.py`）：檢查項目與 manifest 欄位是否足以讓老師重現；每個 seed 一個子目錄的規劃方式；`run_experiment` 只有加 `--require-preflight` 才會比對預檢（見第 12 點）。
11. 結果稽核（`result_audit.py`）：「重複」只算兩筆以上 done（infra_error 後重跑不算）、必要欄位清單、結束代碼 0/2/3/4 的區分，待組員確認。
12. `--require-preflight` 目前是 opt-in，預設行為不變；是否改成預設強制，待組員確認後再改。
13. 一鍵流水線（`formal_pipeline.py`）：**正式參數（seed 數、reps、故障率、故障種類、區域）待組員與老師決定**；合併所有 seed 計算成功率的方式（目前把各 seed 的回合放在一起，算一個 Wilson 區間）待確認，`result_breakdown` 已加「逐 seed 對照」供比較；只是對照，預設口徑不變。若各 seed 差很多，可能代表故障表或情境不夠均勻，到時再和組員、老師決定要不要改用分層或其他口徑；各 seed 的 `summary.json` 續跑時會重新產生（沿用 run_experiment 行為），是否也要改成另存待確認。合成數字不可當研究結果。
14. 實驗設計估算（`experiment_design.py`）：**正式參數（目標半寬、seeds、reps、區域、故障率）仍待定**；預期成功率要用什麼依據（不可用合成數字）、是否要依區域或 seed 分層計算區間，待組員與老師確認。
15. 分層與配對（`result_breakdown.py`）的口徑待確認：
    - 分層維度只到區域。
    - 失敗原因的兩種計數方式，以及把數字換成 N 合併類型的做法。
    - 配對單位是同一個 summary 檔加上同一個 (任務, 區域, rep)。
    - 是否採用雙尾 McNemar exact。
    - 多個任務或區域一起比較時，要不要做多重比較校正。
    - 故障分層的口徑：多故障回合在每一種故障各計一次；`none` 和 `not_recorded` 分開；`unknown` 自成一類。故障指的是伺服器有注入，不代表代理一定受到影響；例如 `stale` 時代理可能剛好不需要那筆資料。
    目前只有 A0，配對是預留功能。
16. 報告整合與時長（草稿）：
    - `formal_pipeline` 的 `report.md` 改成**預設附上分層與時長**（`--no-breakdown` 可以關掉），這個預設是否保留，待組員確認。
    - p95 採用最近秩法（不內插），以及是否把 infra_error 回合的 `seconds.total` 算進時長，待確認。
    - 目前沒有 `duration`、`elapsed` 欄位；要不要統一欄位名稱，待確認。
    合成數字不可當研究結果。
17. 設計檢查（`formal_pipeline --target-half-width`，草稿）：
    - 正式目標半寬要訂多少（例如 0.1），待組員與老師確認。
    - 假設成功率要用多少（目前預設 0.5，最保守），待組員與老師確認。
    - reps 不足時，目前只警告；要不要改成阻擋（例如給新的結束代碼），待組員與老師確認。
    - 估算把每回合當成獨立的伯努利試驗，也沒有扣掉 infra_error，真正的區間可能更寬。合成數字不可當研究結果。

18. 多重比較校正（`result_breakdown --holm`，草稿）：
    - 要不要採用 Holm，或改用其他方法（例如 Bonferroni 或 FDR），待組員與老師確認。
    - 校正範圍要用整份報告（目前：整體加各任務放在同一族），還是依任務分組，或只校正各任務、不含整體，待組員與老師確認。整體是各任務合併的結果，和各任務並不獨立，放在同一族會偏保守。
    - CSV 要不要加校正欄，待確認；目前不加。合成數字不可當研究結果。

19. 流水線 CSV（`formal_pipeline --breakdown-csv`，草稿）：要不要改成預設產出、檔名 `breakdown.csv`，以及失敗時用新的結束代碼 41（目前這樣做，和「40 報告失敗」分開），待組員確認。合成數字不可當研究結果。

20. 流水線 Holm（`formal_pipeline --holm`，草稿）：要不要等 A1–A3 加入後改成預設開啟，以及校正失敗沿用「40 報告」這個結束代碼是否合適，待組員確認；校正方法和比較族的待確認事項同第 18 點。合成數字不可當研究結果。

21. `result_stats` 獨立 CLI（草稿）：缺欄位時目前整批拒絕（結束代碼 3），還是要改成略過並警告；必要欄位要不要再加 `zone`、`rep`；給目錄時要不要再往下找更多層。這些待組員確認。合成數字不可當研究結果。

22. 稽核 CLI 檔案模式（`result_audit --results`，草稿）：推不出 seed 時要不要加 `--seed` 手動指定、摘要檔旗標名稱 `--report`（因為 `--out` 已經是輸出目錄）是否合適，待組員確認。合成數字不可當研究結果。

23. 分層 CLI 的 results.jsonl 模式（`result_breakdown --results`，草稿）：沒給 `--summary` 時，預設用 checker 重新判分，還是要求一定要有 summary；壞行要整批拒絕（目前的做法），還是略過並警告。這些待組員確認。合成數字不可當研究結果。

24. A0 獨立 CLI（`rule_baseline.py`，草稿）：伺服器有回應但不是 200 時，目前結束代碼是 0（當成 A0 正常回報），要不要另給一個代碼；結束代碼 5 的定義（只算完全沒有 HTTP 回應）是否合適。這些待組員確認。合成數字不可當研究結果。

25. CLI 一致性（`test_cli_help.py`，草稿）：
    - `experiment_design --help` 原本會崩潰：help 字串的「95%」被 argparse 當成格式字元，丟 ValueError、結束代碼 1。已做最小修正：改寫成 `95%%`，畫面上仍顯示 95%。功能、預設值、結束代碼都沒改，另加回歸測試。
    - 結束代碼不一致，這次只記錄、沒有改：`run_experiment`、`smoke_matrix` 用法錯誤回 2，其他錯誤回 1；`experiment_preflight` 的預檢失敗和用法錯誤都回 2；其他 CLI 用 3 表示檔案錯誤、4 表示用法錯誤。要不要統一，待組員確認。合成數字不可當研究結果。

26. CI（`.github/workflows/test.yml`，草稿）：觸發範圍要不要限縮到特定分支（目前所有分支的 push 和所有 PR 都會跑）、要不要加 Windows／其他 Python 版本、要不要設成合併前必須通過；`requirements.txt` 裡 pytest、pyyaml、openapi-spec-validator 沒有固定版本，要不要鎖版本。這些待組員確認。合成數字不可當研究結果。

27. 流水線設定檔（`formal_pipeline --config`，草稿）：設定檔錯誤沿用結束代碼 4 是否合適；相對路徑要以工作目錄為準（目前的做法），還是以設定檔所在位置為準；設定檔雜湊目前另外記在 manifest 的 `config_source`，不改指紋，細節見第 28 點；CLI 沒辦法關掉設定檔已開啟的布林旗標，這樣是否可以接受。這些待組員確認。範例數值不是正式參數，合成數字不可當研究結果。

28. 設定檔來源記入 manifest（`config_source`，草稿）：
    - 續跑時雜湊不符，目前回 10（和指紋不符相同），還是要改成 4。
    - 雜湊目前是整個檔案的位元組，只改 `_comment` 或排版也會被拒絕；要不要改成只算正規化後的參數。
    - 先前 manifest 沒有記錄設定檔時，目前只提醒、不拒絕。
    - 續跑時沒用 `--config`，但先前的 manifest 有記錄設定檔，目前允許續跑。
    這些待組員確認。合成數字不可當研究結果。

29. 報告顯示設定檔來源（`report.md`，草稿）：目前只顯示路徑和 SHA-256；要不要另外列出 `resolved`（絕對路徑）；續跑後報告只顯示當次 manifest 的來源，要不要把先前幾次的來源也列出。這些待組員確認。合成數字不可當研究結果。

30. 稽核 `--json` 摘要（`result_audit`，草稿）：
    - 原本 `--json <路徑>` 已經是寫檔，所以這次用「`--json` 不給路徑就印到 stdout」來區分。要不要改成另一個旗標名稱，例如 `--summary-json`。
    - `--json <路徑>` 的檔案新增了 `summary` 欄位，這樣是否可以接受。
    - 檔案錯誤時 stdout 也印錯誤 JSON；用法錯誤（4）則沒有 JSON。這樣的區分是否合適。
    這些待組員確認。合成數字不可當研究結果。

31. 統計 `--json`（`result_stats`，草稿）：`groups` 目前直接沿用 `build_stats` 的全部欄位，要不要只留成功率和區間；成功率和區間照存檔值保留 4 位小數；`--json` 時 `--title` 不起作用。這些待組員確認。合成數字不可當研究結果。

32. 分層 `--json`（`result_breakdown`，草稿）：目前沿用分層結果的全部欄位（含各段說明文字），要不要精簡；`--json` 時改輸出 JSON、取代 Markdown，沒有提供兩者同時輸出；頂層 `holm` 布林是為了方便判斷而另外加的。這些待組員確認。合成數字不可當研究結果。

33. 估算 `--json`（`experiment_design`，草稿）：JSON 會取代文字輸出，沒有提供兩者同時輸出；這支程式沒有 `--out`，要不要加寫檔選項；壞輸入沿用結束代碼 4，沒有像其他 CLI 一樣改用 3。這些待組員確認。預期成功率是假設不是結果，合成數字不可當研究結果。

34. 預檢 `--json`（`experiment_preflight`，草稿）：JSON 取代文字輸出，沒有提供兩者同時輸出；JSON 只摘錄 manifest 的部分欄位（不含 git、環境、雜湊），要不要全收；失敗沿用結束代碼 2，沒有改成其他 CLI 的 3／4；寫 manifest 時的 OS 錯誤沿用原本直接丟例外，沒有包成 JSON。這些待組員確認。合成數字不可當研究結果。

35. A0 CLI `--json`（`rule_baseline`，草稿）：摘要只收部分欄位（不含 `evidence`、完整 `writes` 回應），要不要全收；`--json --format md` 目前當用法錯誤；`--json --out` 沿用「stdout 印、同時寫檔」，與其他 CLI 的 `--out`（寫檔、stdout 不印）不同；離線結果的 `zone`、`as_of` 取自 `evidence_ref`。這些待組員確認。摘要不附可否重試欄位。合成數字不可當研究結果。

36. 流水線 dry-run JSON（`formal_pipeline --dry-run --json`，草稿）：`--json` 目前只能和 `--dry-run` 併用，實際執行時要不要也提供 JSON 摘要；schema 取名 `plan/1`，和其他 CLI 的 `summary/1` 不同；JSON 取代文字輸出，沒有提供兩者同時輸出；為了讓 `--json` 也算執行方式，`test_pipeline_config.py` 的欄位對照測試把 `json` 和 `dry_run` 一起排除。這些待組員確認。合成數字不可當研究結果。

37. 冒煙矩陣 `--json`（`smoke_matrix`，草稿）：錯誤時沿用原本結束代碼 1（例外）和 2（argparse），沒有改成 3／4；`--reps 0` 和原本一樣當成完成（0 回合）；不存在的區域要等執行到一半才失敗，留下部分檔案，沿用原本行為沒有先檢查；JSON 取代文字報告輸出，報告仍寫在 `report.md`。這些待組員確認。合成數字不可當研究結果。

38. 執行腳本 `--json`（`run_experiment`，草稿）：錯誤沿用原本結束代碼 1（`SystemExit`／例外）和 2（argparse），沒有改成 3／4；JSON 不含逐回合明細（在 `summary.json`）；`stats --json` 的 `groups` 是 null，因為沒有重新判分；開跑前檢查搬到 `_prepare_run`，文字與順序沒變；JSON 取代文字輸出。這些待組員確認。不附可否重試欄位。合成數字不可當研究結果。

39. 流水線實際執行 `--json`（`formal_pipeline`，草稿）：原本單獨用 `--json` 是用法錯誤（回 4），現在改成實際執行並印 `run/1`，所以 `test_pipeline_dryrun_json.py` 的兩項測試已改成新行為；用法錯誤的 JSON 沿用 `plan/1`；`errors` 照錄流水線原本的原因，稽核不完整時原句含「可加 --resume 重跑」提示，要不要在 JSON 裡拿掉；JSON 取代文字輸出，進度改到 stderr。這些待組員確認。不附可否重試欄位。合成數字不可當研究結果。
