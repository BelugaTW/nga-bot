# Discord bot

Python 3.14。功能：音樂佇列、加權文字計數、跨伺服器排行榜、自動回覆。原有關鍵字及權重保留。

## 啟動

1. 用機器人實際使用的 Python 執行 `python -m pip install -r requirements.txt`。
2. 在專案目錄建立 `.env`；參考 `.env.example`，不要提交真實 token／密碼。
3. Discord Developer Portal 啟用 Message Content Intent。程式使用一般 intents 加上訊息內容及語音狀態，不需要額外開啟所有 privileged intents。
4. 安裝 FFmpeg 和 Deno 2.3+ 或 Node.js 22+。可用 `.env` 的 `FFMPEG_PATH`、`DENO_PATH`、`NODE_PATH` 指定執行檔。
5. 新 PostgreSQL 資料庫先執行 `schema.sql`；既有資料庫不需要重建。本機原有 `count` 已備份並升級為 BIGINT。
6. 執行 `python main.py`。可以從其他工作目錄啟動，設定與資料路徑仍以專案目錄為準。
7. 第一次註冊斜線指令，在後台輸入 `sync`；之後擁有者可用 `/sync`。

## 本機網頁後台

啟動 bot 後，從同一台電腦開啟 `http://localhost:8765`。後台提供 bot 狀態、排行榜、音樂狀態、偵測頻道切換、關鍵字計數與自動回覆規則、發送訊息，以及同步指令／重載模組。排行榜會透過 bot 已有的 Discord 連線查詢使用者的顯示名稱、使用者名稱與頭貼。網頁是規則修改的唯一入口；終端機僅接受 `sync`、`reload`、`restart`。網頁只綁定 `127.0.0.1`，不對區域網路或網際網路開放。若需更改連接埠，在 `.env` 設定 `WEB_UI_PORT`；設 `WEB_UI_ENABLED=false` 可關閉。修改環境變數後請重啟 bot。

左側圖示列可切換伺服器；每個伺服器有獨立的 `?guild=伺服器ID` 網址。規則頁面由上至下顯示全域規則、所選伺服器專屬規則、所選伺服器個別覆寫。全域區塊不隨伺服器變動。可搜尋名稱、在各區塊新增或編輯、刪除專屬或全域規則、停用全域規則在此伺服器的生效狀態，並恢復預設。刪除全域規則會先提示確認。切換伺服器會取消尚未提交的編輯。排行榜仍跨伺服器共用；頁面每 60 秒自動讀取最新狀態。

終端機輸入 `restart`、擁有者執行 `!restart` 或 `/restart`，或按後台「重新啟動」，都會完整關閉並重開 Python 程序，載入 `main.py`、`web_ui.py` 等新程式碼。`reload`／`/reload` 只重載 Cog。新增 `/restart` 後，先執行一次 `sync` 或 `/sync` 才能在 Discord 使用。正在執行的舊版 bot 沒有 `restart` 指令，首次更新仍需手動停止並重新執行 `python main.py`。

部署這版程式後請**完整重啟**一次，以載入新的規則儲存與 Web API。之後在後台修改規則立即生效，不需重載 Cog 或重新啟動。

## 指令與規則

- `!play`／`!p 歌名或網址`：加入歌曲或播放清單，最多 100 首待播。已連線時須與機器人在同一個語音頻道。
- YouTube 的 `/playlist?list=…` 與 `/watch?v=…&list=…` 都匯入清單。yt-dlp 只將清單內歌曲扁平化，最外層轉址仍繼續展開；單曲連結不要帶 `list`。
- `!stop`、`!shuffle` 及所有音樂按鈕：須與機器人在同一語音頻道。舊播放面板失效；停止與斷線清空待播、循環和目前歌曲。
- `!musicdebug`：只有 bot 擁有者能查看執行環境。
- `/sync`、`/reload`：只有 bot 擁有者可以執行。
- `/restart`、`!restart`：只有 bot 擁有者可以執行；完整重新啟動 Python 程序。終端機的 `restart` 與本機後台按鈕也可使用。
- 重載 Music 會停止並斷開語音、清空佇列。失敗的模組會列在回覆中。
- `/list_msg`：唯讀查詢目前伺服器實際生效的自動回覆，包含全域繼承、個別覆寫及專屬規則。修改一律在本機 Web 後台完成；舊 `/del_msg` 已移除。更新後執行 `sync` 以從 Discord 移除舊指令。
- 計數以同一 user_id 跨伺服器累計。最長關鍵字優先，同一段文字不疊加短詞；英文有單字邊界，允許字內插標點，不拼接以空白分隔的文字。只移除網址片段，附件不排除文字。
- 計數權重為 1～1,000,000 的整數；關鍵字為 1～100 字元的非空白文字。關鍵字使用 NFKC 正規化及英文大小寫不敏感比對，正規化後重名會拒絕。自動回覆仍以大小寫敏感的子字串依原順序比對，每則訊息最多回覆一次；`|` 可分隔隨機回覆。
- 全域規則預設在每個伺服器生效。個別覆寫保留原權重／回覆規則的位置，專屬規則排在全域之後。更改全域值不影響既有覆寫；刪除全域規則會一併移除覆寫；全域改名會遷移覆寫。新增與伺服器專屬規則同名的全域規則時，原專屬值會轉為該伺服器的覆寫。衝突時整次操作拒絕。
- 權重變更只影響未來訊息。`nword_stats` 舊分數、排行榜及 PostgreSQL schema 不隨規則修改。

## 規則檔與舊資料遷移

首次啟動自動建立 `keyword_rules.json`、`response_rules.json`。兩者都是 `version: 1` 的 JSON，含 `global` 及 `guilds`；每個 guild 有 `custom` 與 `overrides`。覆寫值為 `null` 表示在該伺服器停用全域規則。原有硬編碼關鍵字與權重會寫入全域設定，原有 `auto_responses.json` 若存在則優先載入其內容。遷移前分別建立 `keyword_rules.json.defaults.bak` 與 `auto_responses.json.pre-rules.bak`；沒有舊回覆檔時建立 `response_rules.json.defaults.bak`。已存在新版規則檔時不再遷移或覆蓋。JSON 損毀時啟動會報錯並保留原檔，需從備份手動修復。這些設定檔與備份已加入 `.gitignore`。

規則修改使用非同步鎖與原子檔案替換；只有寫入成功才更新記憶體和計數比對快取。改規則無需重啟。舊 `auto_responses.json` 保留作為來源與備份，不再由 bot 修改。既有 PostgreSQL 計數資料不參與遷移。
- 資料庫不可用時定期重試初始連線，並通知該訊息的計數未保存；不切換另一份計數資料，以免後續合併重複。
- 排行榜按鈕先確認 interaction，再查詢；使用 mention 顯示名稱，避免逐一呼叫使用者 API。

## 關鍵字偵測頻道

自動回覆與 n 字計數共用按伺服器分開的白名單。未設定頻道時兩者都不偵測；私訊不偵測。此限制只套用訊息的關鍵字偵測，音樂及其他明確指令照常使用。

更新後重啟機器人，在後台輸入 `sync` 或由 bot 擁有者執行 `/sync`，註冊新指令：

- `/detect_channel add`：啟用目前文字頻道或討論串，也可以指定 `channel`。
- `/detect_channel remove`：停用目前頻道，也可以指定 `channel`；刪除最後一個設定後，該伺服器完全停止偵測。
- `/detect_channel list`：查看目前伺服器的偵測頻道。

以上只有 bot 擁有者可用，修改立即生效，原子保存到專案目錄 `detection_channels.json`，重啟／重載不會遺失。討論串需單獨加入，沒有繼承母頻道設定。設定檔不加入 Git。

## 資料工具

- `python import_counts.py`：只驗證舊 `nword_counts.json`，不連資料庫。
- `python import_counts.py --apply`：明確匯入，以 JSON／資料庫中較大值為準。可重跑，不會重複加分或降低既有數字；不自動執行。
- `python upgrade_counts.py`：唯讀檢查 count 欄位。
- `python upgrade_counts.py --apply`：先在 `.backups/` 原子保存所有現有計數，再將 INTEGER 擴充為 BIGINT；核對數值一致才提交。鎖等待最多 5 秒；失敗回復交易。
- `python inspect_environment.py`：只顯示 token 快取是否已過期、資料庫欄位／限制型別，不顯示憑證值。

`.cache` 及舊 bot.log 已停止 Git 追蹤，本機檔案保留；日誌、快取、備份、個人回覆設定都被忽略。唯讀檢查確認目前 `.cache` 的到期時間已過；沒有改寫 Git 歷史。

## 驗證

```powershell
python review_checks.py
python -m unittest -v test_rule_settings test_rule_runtime
python integration_checks.py
python integration_checks.py --youtube
```

第一個完全離線，不登入 Discord、不使用正式資料庫、不啟動 FFmpeg。第二個只用 PostgreSQL 的 session-local 臨時表驗證升級，以及本機生成音訊驗證 FFmpeg；不讀写正式計數。第三個另外測試先前失敗的 YouTube 歌曲，會使用網路。

本次驗證：原有 44 項離線測試及新增 12 項規則／listener 測試通過；PostgreSQL session-local 臨時表升級與本機 FFmpeg 整合測試通過。未執行 `--youtube` 網路測試，也尚未用新版程序登入 Discord 做端到端測試。

`cogs/bot.log`、`cogs/yt_dlp.log`、`cogs/ffmpeg.log` 自動輪替，每個最多 2 MB，保留 3 份歷史。分享日誌前留意 FFmpeg 可能寫入完整的串流網址。

## 音樂穩定性與算力

音訊在獨立執行緒提前讀取。起播先累積 3 秒音訊，最多保存 10 秒；播放器讀取不等待網路，短暫連線停頓由緩衝吸收。若緩衝耗盡則暫時送出靜音，保留後續封包順序，不加速追趕。網路中斷長於緩衝仍可能聽到停頓。

強制 libopus 重編碼為 20 ms 封包，與 Discord 的送包節奏一致。預設 FFmpeg 設定最多 4 個執行緒（不超過邏輯 CPU 數），Windows 的該 FFmpeg 子程序使用 AboveNormal 優先度；編碼器實際使用多少執行緒取決於其支援，這不代表保留四個核心。

可在 `.env` 調整 `MUSIC_FFMPEG_THREADS`（1–16）、`MUSIC_FFMPEG_PRIORITY`（above_normal／normal）、`MUSIC_BUFFER_SECONDS`（1–30）、`MUSIC_PREFILL_SECONDS`（0.02–10，不超過緩衝容量）。新增環境設定後完整重啟。`!musicdebug` 可顯示實際配置；日誌的「音訊緩衝耗盡」表示連線停頓超過當時預存音訊。
