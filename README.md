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

## 雲端部署

跨網路量測請參閱 [Railway 部署說明](CLOUD.md)。雲端版使用獨立的金鑰及持久磁碟。請使用專用的雲端入口，勿直接公開本機啟動程式。

## 在 Windows 啟動

在 wifi-sense 資料夾雙擊 **啟動手機連線版.cmd** 即可讓手機上傳。只在電腦上操作可雙擊 **啟動系統.cmd**。兩者都用 8081，擇一啟動並保持視窗開啟。重複啟動會重新開啟現有後台。若要切換連線模式，先在原本的啟動視窗按 Ctrl+C，再啟動另一版。請從瀏覽器開啟 http://127.0.0.1:8081/ ，直接開 HTML 檔無法呼叫 API。

換電腦或初次部署時，請先安裝 Python 3.12，再到專案根目錄建立虛擬環境並安裝套件。

~~~cmd
py -3.12 -m venv venv
.\venv\Scripts\python.exe -X utf8 -m pip install -r web\requirements.txt
~~~

原本的 CMD 指令也可以繼續使用。

~~~cmd
.\venv\Scripts\python.exe web\serve.py --host 0.0.0.0 --port 8081
~~~

省略 --host 時僅限本機，省略 --port 時預設為 8000。僅在信任的私人網路開放手機連線，HTTP 傳輸未加密。網站管理金鑰每次啟動時產生，本機透過 127.0.0.1 或 localhost 開啟可自動登入。其他電腦要進入管理頁，需輸入啟動視窗顯示的網站管理金鑰。請勿將管理金鑰提供給量測裝置。

## 製作團隊管理後台

在首頁查看 API 流量、回應時間、錯誤率、程序 CPU 和資料磁碟用量。統計取自本次啟動後最近 15、30 或 60 分鐘，排除登入初始化和自動更新。服務重啟後重新統計。操作紀錄保留客戶授權與版本異動，不記錄客戶量測內容。裝置數是曾上傳的不同裝置總數，不代表目前在線。

| 角色 | 可執行的操作 |
|---|---|
| 製作團隊 | 使用 /api/admin 查看平台狀態、新增組織、調整授權、管理版本。管理金鑰無法讀取區域、量測、預測、報表、客戶金鑰或維修紀錄。 |
| App 1 量測人員 | 使用該組織的量測金鑰列出可用區域、測速、上傳。可用 /api/rooms、/api/ping、/api/ingest、/api/probe。錨點沿用 /api/anchor/ingest。 |
| App 2 客戶維修人員 | 使用該組織的維運金鑰管理區域、查詢實測、歷史、警示及既有實驗功能。維運 App 尚待開發。 |

### 新增客戶

1. 在「客戶與授權」新增組織。未填註冊碼可先存為「待綁定」。未填到期日代表無期限，填寫後有效至該日台灣時間結束。暫停或到期時，兩個 App 後續的 API 請求都會被拒絕，既有資料保留。
2. 將 web/client_keys.py 單獨提供給客戶。客戶在自己的電腦執行 `python client_keys.py`，分開保管兩組隨機金鑰。只將最後一行註冊碼交給團隊，內容是兩個 SHA-256 摘要。金鑰遺失時管理網站無法找回或更換。
3. 在該組織按「管理」，貼上註冊碼並儲存。伺服器依金鑰決定角色和所屬組織，不採信請求內的客戶代碼。這一版按組織與角色授權，尚未細分到個別人員或裝置。
4. 新組織不會預先建立任何區域。維運 App 完成前，客戶可在 /docs 的 CustomerBearer 輸入自己的維運金鑰，用 POST /api/rooms 建立區域，例如 `{"name":"二樓","floor":"2F"}`。使用後清除授權。App 1 輸入伺服器根網址與量測金鑰，按「連線並載入區域」後即可量測。用維運金鑰查詢 GET /api/snapshot 驗收。
5. 既有工作區保留原本 data/mobile.sqlite3 和 data/models/。量測金鑰在本機啟動視窗中顯示，可用 WIFI_SENSE_MOBILE_TOKEN 固定。既有工作區預設不開放維運存取，需另設不同的 WIFI_SENSE_OPS_TOKEN。兩者均應使用長度至少 32 的隨機英數字串。新組織不共用這兩組金鑰。

### 版本與 API

- 「App 版本」可下載已建置 APK、發布及撤下更新。App 1 預設從同層 WiFi-Sense-System/android/app/build/outputs/apk/debug/app-debug.apk 讀取測試版。正式發行前應更換為已簽署的正式建置。可用 WIFI_SENSE_APK 與 WIFI_SENSE_OPS_APK 分別指定兩個安裝檔。檔案異動時需重新確認發布。
- App 更新介面為 GET /api/updates/collector 和 GET /api/updates/maintenance，下載時在對應路徑後加 /apk。更新 API 依角色授權。手機端尚未串接自動更新。模型頁只發布版本說明到 GET /api/updates/model，未部署正式預測模型。
- [合成測試台](http://127.0.0.1:8081/console) 只呼叫 /v1，區域查詢、通知和工單均為測試資料。故障注入只影響重播工具。完整介面見 [API 文件](http://127.0.0.1:8081/docs)。
- 團隊設定、授權與版本公告存於 data/mobile.platform.sqlite3。新客戶各自使用 data/mobile.sqlite3.tenants/ 下的獨立資料庫與模型目錄。備份時請涵蓋整個資料目錄並限制存取。網站的權限限制不代表主機管理員無法讀取磁碟。舊 web/dashboard/ 原始檔保留，不透過網站提供或打包上傳。

## 自動測試

~~~cmd
.\venv\Scripts\python.exe -m pytest web -q
.\venv\Scripts\python.exe -m pytest src/dt-api -q
~~~

## 規則

- 不上傳資料庫檔、原始量測資料（含 BSSID）、金鑰，見 `.gitignore`。
- `src/dt-api/openapi.yaml` 由程式產生，要改規格就改程式，再執行 `python export_openapi.py`。
- 合成資料上的任何數字都不可以當研究結果。
