# WiFi-Sense

**基於手機端量測與數位分身之 Wi-Fi 品質預測預警與 AI 維運決策研究**
Wi-Fi Quality Forecasting, Early Warning, and AI-Driven Operations Decisions Using Smartphone Measurements and a Digital Twin

指導教授：陳明僑 助理教授｜組員：莊育綸、林柏璋、林正洋、林柏岳

## 目錄

| 資料夾 | 內容 | 負責 |
|---|---|---|
| `src/analysis/` | 分析管線 `pipeline.py`、合成資料 `synthetic.py`（老師參考實作） | 林柏璋 |
| `src/dt-api/` | 數位分身 API：重播伺服器、混沌層、checker、37 項測試（老師參考實作） | 林正洋、林柏岳 |
| `web/` | 專題網頁與 API 測試台；`serve.py` 把網頁和 API 放在同一台伺服器 | 林柏岳 |

## 在本機啟動網頁與 API

需要 Python 3.10 以上。在專案根目錄執行：

```bash
pip install -r src/dt-api/requirements.txt
python web/serve.py
```

打開 http://127.0.0.1:8000/ 是網頁與 API 測試台，http://127.0.0.1:8000/docs 是 API 說明頁。
第一次啟動會自動產生合成資料。要注入故障：`python web/serve.py --seed 1 --task D4 --rep 0 --fault-rate 0.5`。
要讓同一個網路的其他電腦連進來，加 `--host 0.0.0.0`。

跑老師的 37 項測試：

```bash
cd src/dt-api
python -m pytest -q
```

## 規則

- 不上傳資料庫檔、原始量測資料（含 BSSID）、金鑰，見 `.gitignore`。
- `src/dt-api/openapi.yaml` 由程式產生，要改規格就改程式，再執行 `python export_openapi.py`。
- 合成資料上的任何數字都不可以當研究結果。
