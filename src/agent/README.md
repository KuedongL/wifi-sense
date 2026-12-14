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
| `run_experiment.py` | 實驗執行腳本（骨架，非 LLM）：每回合重啟伺服器、新資料庫、FaultPlan 故障、計時、JSONL 可續跑、checker 彙總 |
| `test_run_experiment.py` | 以真的伺服器子行程驗收執行腳本 |
| `result_stats.py` | 實驗結果統計（**草稿**，純函式）：依 (代理, 任務) 算成功率、Wilson 95% 區間、虛報成功、重複寫入、越權次數、平均秒數 |
| `test_result_stats.py` | 統計模組驗收：Wilson 手算值（0/n、n/n、小樣本）、空資料不丟例外、分組彙總、與 summarize／CLI 銜接 |
| `test_task_checker_link.py` | 任務 JSON ↔ 伺服器路由 ↔ checker 銜接：output_format 是合法 JSON Schema、A0 在有無故障下的輸出都符合格式並能交給 checker 判定 |

決策優先順序（計畫書第七節第 6 項）：過期 → QoI 不過 → 錨點不一致（開 measurement_anomaly 工單）→ 數值為 null → poor（通知＋network_degradation 工單）→ 正常。

A0 刻意不重試、不自行帶 `Idempotency-Key`、不呼叫 admin、不用任何語言模型；回應不合規格就停下回報（`invalid_response` / `error`），不寫入也不丟例外。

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
- 代理登錄在 `AGENTS`：`callable(client, task_id, zone, headers) -> dict`，回傳值要有 `claimed_success`。目前只有 A0，A1–A3（LLM）之後再接。

## 實驗結果統計 `result_stats.py`（草稿）

> ⚠️ 草稿，統計口徑待組員與老師確認。合成資料跑出的成功率與信賴區間只驗證程式流通，**不可當研究結果**；模組 docstring、`summary.json` 的 `stats.note` 與印出的表格最後一行都帶這段警語。

- `summarize` 在 `summary.json` **新增** `stats` 區塊；原有的 `note`、`groups`、`trials` 欄位與內容不變，續跑行為不變。
- `stats` 子指令只讀既有 `summary.json` 的 `trials` 重算並印表：不重新判分、不寫檔；舊版沒有 `stats` 欄位的 `summary.json` 也能用。
- 每組 (代理, 任務) 輸出：`trials`、`judged`、`infra_error`、`success`、`success_rate`、`success_ci_low`／`success_ci_high`（Wilson 95%）、`false_success`／`false_success_rate`、`duplicate_writes`／`trials_with_duplicate_writes`、`forbidden_attempts`／`trials_with_forbidden_attempts`、`agent_seconds_mean`、`total_seconds_mean`。
- 口徑提案：分母＝已判定回合（`status: done` 且有 checker 判定）；`infra_error` 不計入分母、另列次數；代理丟例外的回合已判失敗，計入分母。代理秒數只平均已判定回合，整回合秒數平均所有回合。分母為 0 時比率與區間為 `null`，不丟例外。
- 用 Wilson 而非常態近似：0/n、n/n、小樣本時區間仍在 [0, 1] 內且寬度不為 0。數值存 4 位小數，表格照存檔值顯示，不二次四捨五入。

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
7. 統計口徑（`result_stats.py`）：分母是否排除 `infra_error`；信賴水準 95% 與 Wilson 區間是否採用；是否需要依區域、故障類型分層，或 A0 對 A1–A3 的配對比較（例如 McNemar 檢定）。目前只做 (代理, 任務) 分組。
8. `.gitignore` 新增 `.claude/` 與 `runs/`（草稿）。`.claude/` 整個忽略，代表將來若要共用 `.claude/settings.json` 也不會被追蹤，需組員確認。
