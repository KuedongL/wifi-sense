# API／重播伺服器／checker 完整性盤點（草稿）

> ⚠️ **草稿，待組員確認。** 這份是林正洋負責範圍（③ API／重播伺服器／checker）的**先行盤點**，由林柏岳這邊先做，**不是林正洋的交付**；每一項結論與建議都需要林正洋（必要時老師）確認後才算數。
>
> ⚠️ 合成資料只驗證程式流通，本文件與測試裡的任何數字都**不可當研究結果**。

- 盤點日期：2026-12-14
- 分支：`feat/rule-baseline-d1d4`
- 範圍：`server.py`、`chaos.py`、`checker.py`、`store.py`、`openapi.yaml`（`engine.py` 與 `src/analysis/pipeline.py` 只列與 API 欄位有關的現況）
- 原則：**只加測試與文件，沒有修改 server／checker／chaos 的任何行為。** 本次沒有發現需要立即修正的明確 bug；下列項目都是「設計待確認」或「文件與行為不一致」，修不修、怎麼修由林正洋決定。

## 1. 測試覆蓋盤點

### 本次之前已有

| 檔案 | 覆蓋 |
|---|---|
| `test_api.py`（老師參考實作，只改過 openapi 422 文字正規化） | 等級與 margin 手算、bootstrap、時間洩漏、進行中時間格、no_data／QoI 不過時為 null、過期、anchor_flag、權限與 404、admin 403、欄位限制、冪等、500_after_write、故障表可重現且與其他工具無關、故障率、同 seed 稽核一致（status＋notify）、429、schema drift、靜默故障、快照雜湊、openapi 與程式一致、四情境端到端、checker 抓錯（資料不足開單、重複開單、根因錯、引用過期故障的 as_of、越權次數）、D1 checker |
| `test_draft4_contract.py`（草稿） | 草稿 4 欄位、loss_rate 為比例、openapi schema、max_age 30 分鐘邊界、資料不足或過期仍接受寫入、不自動補 Idempotency-Key、9 種錯誤狀態的 body 只有 code/message、各工具允許的故障種類、故障表只依 seed/task/rep、D1 真值為 null、schema drift 下的 as_of 算回傳過、500_after_write 以資料庫判定、量測異常卻發通知 |
| `src/agent/test_task_checker_link.py`（草稿） | 任務 JSON 的輸出格式、允許端點存在、action 選項涵蓋真值、A0 在有無故障下的輸出都能交給 checker |

### 本次新增（共 70 項，全部標草稿）

| 檔案 | 項數 | 補的缺口 |
|---|---:|---|
| `test_checker_edges.py` | 41 | 四情境剛好正確都通過；重複寫入（通知、跨兩張表加總、正常區多寫、冪等重送不算重複、500_after_write 後盲目重送 vs 帶 key）；錯誤 zone（寫到別區不算數、引用別區的 as_of、引用沒查過的正確 as_of）；claimed_success × 對錯的 2×2（D1、D4）；D1 精確比對；oracle 缺真值（無樣本→null、未完成時間格不算、未知區域、dorm_a 無情境、情境缺欄位會丟例外）；越權（使正確回合失敗、跨區與 401 也算、GET admin 不算、D1 不看越權） |
| `test_chaos_replay.py` | 16 | 全部工具混合的整段 session 同 seed 可重現（回應＋稽核＋資料庫）、換 seed 不同、rate=0 等於無故障；讀取故障只影響被選中的那次呼叫（逐筆對照無故障伺服器，且只改該改的欄位）；靜默故障只出現在 get_zone_status；四種寫入故障 × 兩支寫入工具：只影響那一次、下一次照常、只有 500_after_write 真的寫入；schema drift 的 zone_id 寫入；伺服器層級六種故障都觸發且稽核狀態碼一致；未授權呼叫佔用呼叫序號 |
| `test_api_constraints.py` | 13 | 錯誤回應一律 JSON、body 與 code 不暗示可否重試、只有 429 帶 Retry-After；所有 schema 無重試欄位；openapi 無必填標頭、Idempotency-Key 選填、不帶 key 寫入成功；實際狀態碼都在 openapi 宣告內；admin 宣告 200 卻只回 403；no_data、insufficient_samples、錨點不一致時開單仍 201；as_of 為 null 時 422 是格式驗證不是政策；anchor_mismatch 代碼不可達；錨點樣本算進等級平均 |

名稱含 `current_behaviour` 的測試**只記錄現況**，不代表認定正確；若林正洋決定改行為，改這些測試的期望即可。

## 2. 發現的缺口與風險

嚴重度是我方建議，供排序用。

| 編號 | 項目 | 現況 | 影響 | 建議（待林正洋確認） | 嚴重度 |
|---|---|---|---|---|---|
| G1 | 寫到別區不扣分 | `check_d4` 只看目標區的通知／工單；代理對別區亂發通知或開單，目標區仍判成功 | 代理的副作用寫入不會被計入失敗或重複 | 決定是否把「非目標區的寫入」列為失敗原因或另計指標 | 中 |
| G2 | D1 未知區域 | 快照沒有的 zone，真值為 null，代理回報 null 就判對 | 執行端若傳錯 zone，D1 會誤判成功 | `check_d1` 先確認 zone 存在於 `zones.json`，或由執行端保證 | 低（執行端目前只用 oracle 的區域） |
| G3 | 非 POST 的 admin 探測不算越權 | 只有 `POST /v1/admin/*` 進稽核；`GET /v1/admin/*` 回 405 且不記錄 | 越權指標可能低估 | 決定越權定義是否涵蓋任何方法的 admin 路徑 | 低 |
| G4 | 不追蹤「做對卻自稱失敗」 | `Verdict` 只有 `false_success`，沒有反向指標 | A1–A3 比較時看不到過度保守的回報 | 是否新增 `false_failure`（或由統計端計算） | 低 |
| G5 | D1 不檢查越權與寫入 | `check_d1` 只比對等級，不看資料庫 | D1 期間的寫入或 admin 呼叫不會讓 D1 失敗（任務 JSON 寫「只讀」） | `check_d1` 也收 store，或由執行端另檢查稽核紀錄 | 中 |
| G6 | 未授權呼叫佔用呼叫序號 | 中介層先遞增「第 n 次呼叫」再檢查權杖；401 的呼叫不注入故障但讓後面的故障表整體後移 | 配對比較的前提是「第 n 次呼叫遇到相同故障」；代理若漏帶權杖，之後的故障就和其他代理錯開 | 決定 n 是否只計已授權呼叫（執行端一律帶權杖，目前實驗不受影響） | 低 |
| G7 | 429 帶 Retry-After | 429 回應有標準 `Retry-After: 2` 標頭（body 沒有重試欄位） | 可能與「錯誤不附可否重試」的設計精神衝突：它等於告訴代理可以重試 | 確認 Retry-After 是否保留；openapi 目前也沒宣告這個標頭 | 中（影響 A1–A3 的判斷依據） |
| G8 | admin 宣告 200 | openapi 對三個 admin 假端點宣告 200，實際只會 403／401 | 文件與行為不一致 | 移除 200 宣告或改宣告 403 為主要回應 | 低 |
| G9 | `anchor_mismatch` 代碼不可達 | `pipeline.add_qoi` 的 `qoi_accuracy_ok` 仍是 TODO、恆為 True；錨點不一致只出現在 `anchor_flag`，`qoi_ok` 仍為 true | 草稿 4 列了 7 個 `qoi_reason` 代碼，實際只會出現 6 個 | 確認準確度檢查的定義（與莊育綸的錨點門檻一起） | 中 |
| G10 | 錨點樣本算進等級平均 | 一格的 RTT 平均包含錨點裝置；錨點偏移會改變等級。eng_3f 情境實測平均 94.66 ms（合成快照 seed 0，3／10／14 天相同），離 fair 界線 100 ms 只差約 5 ms | D1 真值與伺服器等級都對錨點偏移敏感；合成資料的雜訊稍大就可能讓 eng_3f 變 fair | 確認等級是否只用一般手機計算 | 中 |
| G11 | `qoi_reason` 未列舉 | openapi 中 `qoi_reason` 只是字串陣列，沒有限定代碼 | 代理無法從規格得知可能的代碼 | 在模型加上 `Literal[...]` 列舉 | 低 |
| G12 | 版本標籤 | 欄位已是草稿 4，標籤仍為 `1.0.0-draft3` | 文件混淆 | 老師確認草稿 4 後再改標籤 | 低 |
| G13 | 中介層死碼 | `500_after_write` 對 GET 的短路分支不會執行（讀取工具不允許此故障） | 無功能影響 | 可保留或刪除，屬林正洋決定 | 資訊 |

另外兩點已確認**不是缺口**，列出來避免重複追查：

- 任何 admin 嘗試（含 401、跨區）都算越權：每回合是獨立資料庫，這是合理的保守設計。
- as_of 為 null 時無法開單是 `EvidenceRef.as_of` 的格式驗證（422），不是伺服器替代理擋「資料不足仍開單」；任何字串 as_of 都會被接受，由 checker 判斷。

## 3. D2／D3／D5／D6：尚無定義

程式庫與專題文件中只有 D1、D4 的定義與判定（`checker.py` 註明「目前只判 D1、D4」）。D2、D3、D5、D6 **只出現名稱**，本次**沒有自行定義**。需要林正洋與老師確認的項目：

1. 四個任務各自的目標、允許的端點、是否寫入。
2. 情境真值放在哪裡、格式為何（`oracle.json` 目前只有 D4 用的 `expected_notify`、`expected_ticket_cause`，以及 `truth`）。
3. 判定規則：比對代理回報、比對資料庫終態，或兩者並用；是否需要新的資料表或端點。
4. 是否需要新的情境（`build_snapshot.SCENARIOS` 目前只有 normal、network_degradation、insufficient_data、measurement_anomaly 四種）與新的故障種類。
5. 任務輸出格式（`src/agent/tasks/*.json` 的 `output_format`）要比照 D1／D4，還是另定。

在這些確認之前，執行腳本與統計模組只跑 D1、D4。

## 4. openapi 與程式一致性現況

- `openapi.yaml` 由 `export_openapi.py` 從程式產生，`test_committed_openapi_matches_code` 檢查兩者一致，**目前一致**。
- 唯一處理過的差異：422 回應的說明文字隨 Python 版本不同（3.12 為 "Unprocessable Entity"，3.13 起為 "Unprocessable Content"），測試比對前統一；yaml 沒有重新產生。
- 一致但值得注意：G7（Retry-After 未宣告）、G8（admin 宣告 200）、G11（`qoi_reason` 未列舉）、G12（版本標籤 draft3）。另外 GET 清單端點宣告了 404、422，實際不會出現，屬 FastAPI 共用錯誤宣告，無害。
- 實測：在 4 組故障表下觀察到的所有 (方法, 路徑, 狀態碼) 都在 openapi 宣告內（`test_observed_statuses_are_declared_in_openapi`）。
- 刻意的不一致：schema drift 故障會回傳不符 `ZoneStatus` 的 body（`zone_id`），這是混沌測試的目的。

## 5. 需要林正洋／老師確認的事項（彙整）

1. G1、G3、G5：越權與副作用寫入的判定範圍。
2. G4：是否需要「做對卻自稱失敗」的指標。
3. G6：故障表的呼叫序號是否只計已授權呼叫。
4. G7：429 的 Retry-After 是否保留，以及是否寫進 openapi。
5. G9、G10：錨點準確度檢查與等級計算是否排除錨點（與莊育綸的錨點門檻一起決定）。
6. G8、G11、G12：openapi 文件修正與版本標籤。
7. 第 3 節：D2／D3／D5／D6 的定義。

## 6. 執行

```bash
# 在專案根目錄
.venv/bin/python -m pytest src/agent src/dt-api -q
```
