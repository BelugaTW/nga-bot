# 全資料夾程式審查

> 修復狀態（2026-09-17）：以下內容保留作為修復前的問題紀錄，行號對應舊程式。已完成權限、音樂同步與 session、重載清理、控制檢查、計數、回覆保存、排行榜、EOF／關機清理、Opus 標頭偵測、依賴／設定與日誌修正。`.cache`／bot.log 已停止追蹤，快取到期時間已過；Git 歷史未改寫。正式 count 已備份並擴充為 BIGINT，原值核對一致。舊 JSON 未自動匯入。新版規則、工具與啟動方式見 README.md；review_checks.py 現在驗證修復後的行為。

審查日期：2026-09-17。範圍：main.py、三個 Cog、SQL 種子檔、JSON 舊資料、Git 追蹤清單、忽略規則、IDE 設定，以及診斷日誌。沒有顯示 .env 或 token 的值，沒有登入 Discord、操作正式資料庫、執行 SQL 或重啟機器人。本次新增此報告與 review_checks.py，沒有修改正式功能。

## 優先處理

### 1. P1：管理用斜線指令的擁有者檢查沒有生效

- 位置：main.py:97–109；cogs/auto response.py:46–48。
- `/sync`、`/reload`、`/del_msg` 使用 `commands.is_owner()`。這個裝飾器屬於文字指令系統，沒有加入斜線指令的 `checks`。
- 離線載入實際程式後，三個指令的 `checks` 都是空清單。程式內也沒有其他擁有者檢查；Discord 後台是否另有限制未驗證。
- 影響：未受後台限制的一般使用者可以同步指令、重新載入 Cog、刪除自動回覆。重新載入 Music 還會引發第 5 項的狀態問題。
- 建議：用 `app_commands.check` 實作 `await interaction.client.is_owner(interaction.user)`，加上拒絕時的 ephemeral 回覆。不要單靠指令描述中的「管理員」。

### 2. P1：Git 已追蹤含 access_token 的 .cache

- 位置：.cache；.gitignore:1。
- `git ls-files` 包含 `.cache`。只讀取 JSON 欄位名稱，確認有 `access_token`、`token_type`、`expires_in`、`expires_at`，沒有顯示 token 值。
- 影響：提交或推送這個檔案可能洩漏憑證。是否已推送、憑證是否有效，以及遠端是否公開，本次未驗證。
- 建議：加入忽略規則並停止追蹤該檔案；如果有效憑證已分享或推送，先撤銷／更新。忽略規則不會移除歷史中的內容，歷史清理需另行安排。

### 3. P1：音樂播放沒有同步保護，同時點歌會丟歌

- 位置：cogs/music.py:209、234、291、374。
- `play_next` 在取走歌曲後等待 yt-dlp，此時語音尚未開始播放。另一個點歌指令或回呼可以再次進入 `play_next`。
- 離線測試讓兩次解析同時完成：兩首都被取出，第二次 `voice_client.play` 因為已有播放而失敗，第二首消失，錯誤處理還清掉 `current_track`，影響第一首的循環。
- 建議：每個 guild 使用鎖或單一播放工作，讓選歌、解析與開始播放串行；加上 preparing 狀態。連線也需同步，避免同時 connect。

## 功能與穩定性

### 4. P2：停止後的旧解析／回呼仍可影響新播放

- 位置：cogs/music.py:190、202、234、280、320。
- 停止只清除字典與斷線，沒有取消正在解析的工作，也沒有播放 session 編號。解析完成時只檢查「目前有沒有連線」。
- 觸發：A 歌解析中停止，再快速點 B 歌並重新連線；A 的舊工作會看到新的語音連線，仍可開始播放或修改面板。舊回呼也可能推進新的佇列。
- 外部斷線時 `current_track` 未清除，佇列播完也保留最後一首；重新開循環可能使用過期狀態。
- 建議：停止／斷線增加 session 編號，使所有舊結果與回呼失效；完整清理歌曲與準備中狀態。

### 5. P2：重載 Music 沒有清理正在播放的舊 Cog

- 位置：main.py:48；cogs/music.py:178、280、420。
- Music 沒有 `cog_unload`。重載建立新的空字典，但正在播放的 AudioPlayer 回呼仍參照舊 Cog，原訊息的 View 也保留舊 Cog。
- 影響：新指令與舊按鈕使用不同佇列；歌曲結束時舊佇列仍可能继续播放。失敗的重載還會被吞掉，但 `/reload` 回報全部成功。
- 建議：明確決定重載時停止播放或移轉狀態，取消舊工作／View；回傳各模組成功與失敗，據此產生回覆。

### 6. P2：音樂控制按鈕權限不一致，舊面板持續有效

- 位置：cogs/music.py:124–175、190、331、397。
- 只有隨機按鈕檢查同一個語音頻道；循環、暫停、跳過、停止及 `!stop` 都没有這個限制。`!play` 在已有連線時也沒檢查發指令者是否在同一頻道。
- View 使用 `timeout=None`，停止時只移除字典，沒有停用或刪除原面板。舊按鈕可以影響下一次播放。
- 隨機按鈕在機器人已斷線時可能存取 `None.channel`；暫停／跳過在沒有語音連線時沒有回應 interaction。
- 建議：共用 `interaction_check` 與文字指令檢查；View 綁定播放 session，停止／斷線時停用；所有操作路徑都回應 interaction。
- Music 的文字指令也未限制 guild，DM 中 `ctx.author.voice`／`ctx.guild` 可能不存在。加上 `commands.guild_only()`。

### 7. P2：計數器存在漏計與可繞過的排除規則

- 位置：cogs/counter.py:76–98。
- 訊息只要含網址或附件就整則不計數。已驗證「黑鬼 https://example.com」計分為 0。
- `content_lower.count(word) or clean_content.count(word)` 只取其中一種計數：已驗證「niga n.i.g.a」只計 1 次。不能簡單相加，否則原本就能匹配的字會重複計分。
- 關鍵字逐一計數會計入重疊詞：已驗證「黑鬼吃西瓜」得到 6 分，而字典中完整詞權重是 5。若設計本來就是疊加，這點是規則選擇；否則應以最長詞匹配。
- 刪除所有標點後會連接原本分開的文字；英文採子字串匹配，也可能命中較長單字。應先明確決定偵測規則。
- 建議：只移除網址片段並保留其他文字；以單一匹配流程處理原文／混淆字元，決定長詞與字界規則。

### 8. P2：自動回覆會回應其他 bot，刪除結果不保存

- 位置：cogs/auto response.py:10、32、50；SQL 種子檔。
- 只排除本 bot，沒有排除其他 bot／webhook。離線測試確認會回應其他 bot；遇到會回應相同文字的 bot，可能互相觸發。
- `/del_msg` 只 pop 記憶體字典，重啟或重載立即恢復。SQL 中的 auto_responses 並沒有被此 Cog 使用；該 SQL 不是目前功能的資料來源。
- 建議：忽略 `message.author.bot`，並選擇真正的持久化來源（JSON 或 PostgreSQL）。

### 9. P2：排行榜翻頁在回應前可能等待多次 HTTP 請求

- 位置：cogs/counter.py:16–52。
- 初次 leaderboard 有 defer，但兩個翻頁按鈕没有。每頁最多逐一呼叫 10 次 `fetch_user`，可能超過 interaction 的初始回應期限。
- `fetch_user` 發生 NotFound／HTTPException 時整頁失敗，已有未知使用者備援文字卻無法處理拋出的例外。
- `self.page` 在上一頁查詢前已修改，失敗後頁數與畫面可能不一致；多個使用者同時點按鈕也沒有同步。
- 建議：翻頁先 defer，再 edit 原訊息；用 mention 或安全的名稱備援減少 HTTP；查詢成功後更新頁數並鎖住翻頁。

### 10. P2：終端機 EOF 重試可能形成忙迴圈，關機缺少資源回收

- 位置：main.py:34、57–88。
- `EOFError` 被廣泛的 except 捕捉後立即再次讀取。離線測試確認連續 EOF 仍持續重試；stdin 永久關閉時可能反覆輸出錯誤、消耗 CPU。舊 bot.log 也出現 EOFError，但不是目前版本的直接執行證據。
- 終端機工作沒有保存 reference，MyBot 沒有自訂 close 来取消它，也沒有明確關閉 asyncpg pool。
- 建議：EOFError 結束終端機工作；保留 task 並在 close 取消／等待，再關閉 pool。

### 11. P2：沒有音訊的偵測可能把 Opus 標頭當成聲音

- 位置：cogs/music.py:94–120。
- 這是本次修復期間我新增的程式，也有問題：目前每個非空 packet 都計入 `packets_read`。實際測試第一個 packet 是 19 bytes 的 OpusHead，之後還有標頭。
- 離線測試確認只輸出標頭後 EOF 時不會觸發「沒有音訊」錯誤。FFmpeg 退出碼也沒有由這層可靠處理。
- 建議：排除 OpusHead／OpusTags，再檢查真正音訊；配合目前 discord.py 的 FFmpeg 錯誤傳遞機制。先保留已驗證可工作的串流設定。

## 環境、資料與維護

### 12. P2：資料庫／舊資料缺少可重現的建立與遷移流程

- 位置：main.py:23；cogs/counter.py:105；nword_counts.json；SQL 種子檔。
- 程式與資料夾没有 nword_stats／auto_responses 的建表流程，也沒有 JSON 舊計數匯入流程。現有正式 DB 是否已建表未驗證，不能據此斷言現有資料遺失。
- WordCounter 在 DB 連線失敗時仍呼叫 `None.fetchval`，每則命中訊息只印 DB Error，沒有重連或明確停用提示。排行榜則會一直顯示「連線中」，實際上沒有背景重連。
- 所有資料以 user_id 為鍵，排行榜跨所有 guild 共用。這可能是有意設計，需確認是否預期。
- 舊日誌中計數超過 PostgreSQL INTEGER 上限；目前欄位型別未知，應驗證 count 是 BIGINT、user_id 是 BIGINT，且 user_id 有唯一限制以支援 ON CONFLICT。
- 建議：提供 schema 與一次性、可重跑且不會重複加分的 JSON 匯入工具；明確設定 DB 狀態與復原策略。不要直接自動覆蓋正式資料。

### 13. P3：缺少依賴清單，路徑與設定依賴啟動目錄

- 沒有 requirements.txt／pyproject.toml，新的電腦無法重現環境；Python、discord.py、yt-dlp、EJS、Deno／Node、FFmpeg 都應記錄相容需求。
- main.py 用 './cogs'，從別的工作目錄啟動可能載入不到。模組名稱含空白通常能被目前的 importlib loader 載入，不能直接宣稱載入失敗，但不利一般 import、IDE 與工具。
- DB 的使用者／host／database 写死，只有密碼讀環境變數。匯入 main.py 就會啟動 bot，妨礙正常測試與工具；應使用 main guard。
- 建議：用 __file__ 定位專案目錄，整理依賴與 .env.example（只有欄位名／假值），將所有可部署設定外部化。

### 14. P3：錯誤處理與日誌管理不完整

- cogs/music.py:224、316 的 bare except 吞掉原因，甚至可能吞掉取消訊號。改捕捉預期例外並記錄，其餘向上傳遞。
- 音源解析失敗使用遞迴跳歌，大型失敗清單可能累積堆疊；FFmpeg 啟動／voice.play 失敗則直接 return，剩餘佇列停住。應共用迭代的跳歌與失敗策略。
- 關鍵字查詢使用 nocheckcertificate=True，沒有已知需要，建議移除；這與本次 403 修復沒有直接關聯。
- yt_dlp.log／ffmpeg.log 不輪替，後者可包含完整簽名網址。bot.log 已被 Git 追蹤且含使用者／session 資訊；新增日誌目前未忽略。建議輪替、限制保存、停止追蹤日誌。
- counter.py 的 shutil.ignore_patterns、time；main.py 的 app_commands import 沒有使用；空佇列判斷重複。屬於整理項目，優先度低於上面行為問題。

## 驗證與修復順序

review_checks.py 使用 mock，阻止 Bot.run、資料庫／網路／FFmpeg 呼叫，確認斜線檢查缺失、三種計分問題、回應其他 bot、音樂併發丟歌、標頭偵測漏洞及 EOF 重試。五個 Python 檔案均通過 AST 語法檢查。離線檢查是重現現有缺陷的工具，不代表這些問題已修好。

建議順序：擁有者權限與 token 追蹤 → 音樂的鎖、session、重載與控制權限 → 計數規則與資料保存 → 排行榜、終端機及環境文件。音樂先前的 403 已排除，使用者也確認可播放；不應為了格式整理再隨意改動可用的解析參數。
