# AGENTS.md

給在本專案工作的 AI 代理，人類協作者也適用。這裡只放長期有效的原則，除非使用者要求，否則不要修改。功能、指令與設定說明見 `README.md`。

## 合作方式

- 使用者說「先看看」「先討論」時，只讀不寫。
- 只做被要求的事。發現其他問題就列在回報裡，除非它擋住這次的工作。
- 會影響使用體驗、改變既有規則、動到資料或難以回頭的選擇先問，並附上建議與理由。其餘自行判斷，在回報裡說明。
- 不覆蓋、不提交不是自己改的未提交內容。
- 回報先講結果。沒做、沒驗證、失敗的都要寫出來，失敗附上錯誤訊息。
- 對話、文件、註解、介面文案與提交訊息用臺灣繁體中文，識別字用英文。

## 技術棧

- 資料庫：PostgreSQL，用 asyncpg 存取。計數、規則、偵測頻道等持久資料都以它為準，不新增 JSON 或其他儲存方式。
- 後端：Python 3.14，用 uv 管理環境與依賴，ruff 負責格式化與 lint，pyright 負責型別檢查。後台 API 用 FastAPI。
- 前端：Vue 3、TypeScript、Vite，用 pnpm 管理依賴。
- 不引入功能重疊的替代品。要換技術或新增執行時依賴，先問。
- 新增與修改的 Python 程式都要有型別標註。不用 `Any`、`# type: ignore` 或放寬設定來掩蓋錯誤。
- pyright 全專案至少 `standard`，新檔案用 `strict`，舊檔案逐一升級。
- 還沒符合這套技術棧的舊程式逐步遷移，每次只遷移一塊，不和功能修改混在一起。

## 程式結構

新程式一律照這個結構放：

| 位置 | 職責 |
|---|---|
| `src/nga_bot/bot/` | 啟動、關機與 Cog，只處理 Discord 互動 |
| `src/nga_bot/music/` | 歌曲解析、音訊處理與播放器 |
| `src/nga_bot/rules/` | 規則、關鍵字比對、偵測頻道 |
| `src/nga_bot/db/` | 所有資料庫存取 |
| `src/nga_bot/web/` | 後台 API |
| `frontend/` | Vue 前端 |
| `scripts/` | 遷移與診斷工具，正式程式不匯入 |
| `tests/` | 測試 |

- Cog 和後台 API 是最外層，只解析輸入、呼叫功能模組、轉換結果。`music/`、`rules/`、`db/` 不匯入 `bot/` 或 `web/`。
- 後台 API 不直接讀寫 Cog 或播放器的內部狀態，要透過功能模組提供的公開介面。
- 音樂的每個伺服器狀態集中在一個播放器物件，不用多個以伺服器 ID 為鍵的字典分散保存。
- 一個檔案只負責一件事。
- 還在根目錄、`cogs/` 與 `web/` 的舊程式分批搬移。搬移時不改行為，行為修改另外提交。
- 先找現成的函式再寫新的，不為還沒發生的需求預留架構。

## 必須守住的行為

- 斜線指令的擁有者限制用共用的 `owner_only()`。`commands.is_owner()` 只對文字指令有效。
- 網頁後台只綁定 `127.0.0.1`，保留既有的 Host、Origin 與 token 檢查。
- 規則只能從網頁後台修改，Discord 端只提供查詢。
- 沒設定偵測頻道就不偵測，私訊也不偵測。
- 尚未搬進 PostgreSQL 的 JSON 設定用 `write_json_atomic()` 寫入。檔案損壞時要報錯，不可默默覆蓋。
- 不阻塞事件迴圈。從其他執行緒或事件迴圈操作 bot 時，必須排回 bot 的事件迴圈。
- 修改音樂功能時，保留每個伺服器的鎖與 session 檢查，避免舊的解析結果或回呼影響新的播放。
- `reload` 只重載 Cog。改到 Cog 以外的 Python 模組時，提醒使用者完整重啟；新增或修改斜線指令時，提醒執行 `sync`。

## 資料與安全

- 不提交、不印出 `.env`、token、密碼或真實使用者資料。`.env.example` 只放佔位值。
- 以下操作要先取得明確同意：
  - 執行 `import_counts.py --apply` 或 `upgrade_counts.py --apply`
  - 修改或刪除正式計數、資料表結構或本機規則檔
  - 用真實 token 啟動或重啟 bot、同步指令、發送 Discord 訊息
- SQL 一律用參數化查詢。

## 驗證

每次修改 Python 後執行，全部要通過：

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run python review_checks.py
uv run python -m unittest -v test_rule_settings test_rule_runtime
```

- 專案還沒有 `pyproject.toml` 時，測試改用 `uv run --no-project --with-requirements requirements.txt python …` 執行；ruff 與 pyright 至少不能新增錯誤，並在回報裡寫明檢查方式。
- 改到前端時，另外執行 `pnpm --dir frontend build`，其中要包含型別檢查。前端還沒有 `package.json` 時略過這項。
- 改到網頁時，在瀏覽器確認畫面與操作；沒看過就在回報裡寫明。
- 改到資料庫升級或音訊處理時，再執行 `uv run python integration_checks.py`。它會連到 `.env` 指定的 PostgreSQL，但只使用臨時表。
- `uv run python integration_checks.py --youtube` 會使用網路，只在改到 YouTube 解析時執行。
- 修正錯誤或改變規則時，補上對應的測試。
- 測試失敗就查原因，不略過，也不為了通過而放寬斷言。

## Git

- 做完一小塊並通過驗證就自行提交，不要累積到最後才一次提交。
- 一個提交只做一件事，單獨 `git revert` 不會弄壞其他功能。
- 功能、修錯、重構、格式化、依賴與搬移分開提交。
- 動工前先拆好步驟。改動快超出一件事時，先停下來拆開；大範圍格式化或遷移按模組分批。
- 多步驟的工作開分支。推送、合併與改寫歷史要等使用者明確要求。
- 用 `git add <路徑>` 逐一加入，提交前讀過完整的 diff。
- 提交訊息用一句話說明改了什麼，必要時在內文寫原因。不要只寫 `update` 或 `fix`。

## 文件

- 改了行為、指令或設定，在同一個提交裡更新 `README.md`。
- 文件只寫現況，不寫「本次」「新增」或測試數量。
- 不建立進度、計畫、交接或總結類文件。
