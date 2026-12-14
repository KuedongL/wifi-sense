# WiFi-Sense 雲端部署

這是部署設定與操作說明。只有完成部署、取得 HTTPS 網址且健康檢查成功，手機才能跨網路上傳。

## 一次性設定

1. 在 [Railway](https://railway.com/) 登入並確認使用的工作區及方案。若限免費，請確認方案、剩餘額度及能否建立持久磁碟。免費方案可能休眠，休眠時無法每 30 秒執行預警驗證。請參閱 [方案說明](https://docs.railway.com/pricing/free-plan)。
2. 新建空專案及一個服務。在服務上掛載一個[持久磁碟](https://docs.railway.com/volumes)至 /data。使用單一副本，維持一個程序存取 SQLite 及執行驗證。服務會使用平台自動提供的 RAILWAY_VOLUME_MOUNT_PATH。沒有磁碟時會停止啟動，避免資料在重新部署時遺失。
3. 在服務 Variables 設定 WIFI_SENSE_DASHBOARD_TOKEN 和 WIFI_SENSE_MOBILE_TOKEN。各使用不同的隨機金鑰，長度 32 至 128 字元，可用英數、底線或連字號。可在本機執行以下命令兩次，分別將結果存進密碼管理器與平台 Variables。請勿貼入聊天、程式碼或 Git。

   ~~~cmd
   .\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
   ~~~

## 上傳與啟動

在專案根目錄使用 PowerShell。請先透過 [Railway CLI 登入](https://docs.railway.com/cli/login)，並選擇上面建立的專案和服務。若 CLI 未加入 PATH，請把 railway 換成 railway.exe 的完整路徑。

~~~powershell
railway login
railway link
$bundle = .\venv\Scripts\python.exe -X utf8 bundle_cloud.py
railway up $bundle --path-as-root
~~~

上傳目錄由 bundle_cloud.py 依 .dockerignore 的清單建立。只包含服務程式、介面、Dockerfile、部署設定與已建置的 Android 測試 APK（若有）。排除本機量測、模型、金鑰、虛擬環境與 Git 歷史。請使用此乾淨目錄[上傳](https://docs.railway.com/cli/up)。Docker 建置時會自行產生測試快照。

平台以 web/cloud.py 啟動。等待 /health 成功後在 Settings → Networking 選擇 [Generate Domain](https://docs.railway.com/networking/public-networking)。瀏覽器開啟核發的 HTTPS 網址，登入時輸入網站管理金鑰。網站不提供客戶金鑰。既有工作區的量測金鑰由 WIFI_SENSE_MOBILE_TOKEN 設定，維運存取可另設獨立的 WIFI_SENSE_OPS_TOKEN，格式與長度要求相同。新客戶依 [新增客戶](README.md#新增客戶) 步驟綁定各自的金鑰。

## 驗收

- 未登入時 /api/bootstrap 不會傳回金鑰，/api/snapshot 和 /v1/zones 會拒絕匿名請求。測試台在 /console，雲端重播需網站管理金鑰。
- 手機安裝測試版 1.3，連上欲量測的 Wi-Fi。輸入雲端 HTTPS 根網址及手機量測金鑰，不加 /api、/console 或 :8081。按「連線並載入區域」，選實際場域，按「量測一次」。由客戶持維運金鑰查詢 /api/snapshot。管理網站只能看到裝置總數及全平台 API 統計。
- 雲端量測的 RSSI 取自手機，HTTPS 往返時間、失敗率及選用測速包含外部網路和伺服器影響。第一次連線可能要等服務喚醒，不能把延遲全部歸因於現場 Wi-Fi。
- SQLite 及模型保存在 /data/wifi-sense。請定期備份受保護的完整持久磁碟，涵蓋平台授權資料和所有客戶子目錄，並檢查磁碟用量。合成重播的工單和通知仍為測試用途，程序重啟時會清空。
