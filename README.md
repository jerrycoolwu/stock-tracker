# 台股追蹤器（第一版）

以你的持股為主軸：看每檔的 **集保大戶持股變化**、**三大法人買賣超**，以及 **當天哪個族群最強/最弱**。
只用 Python 內建套件，不用 `pip install`，資料全部來自免費公開來源，不需要任何帳號或金鑰。

> 這是資訊工具，不是投資建議。

## 怎麼跑

需要 Python 3.9 以上。

```
cd stock-tracker
python tracker.py check     # 先檢查每個資料來源在你的網路下連不連得到
python tracker.py           # 啟動，然後打開 http://127.0.0.1:8765
```

- 第一次啟動會自動抓收盤資料，三大法人會往回補 20 個交易日（為了不被交易所擋，每次請求間隔約 3 秒，大約要 2～3 分鐘）。
- 只想先看畫面：`python tracker.py demo`（隨機示範數字，不連網）。
- 只跑一次更新、不開畫面：`python tracker.py update`（可以放進排程）。
- 程式開著時會自己排程：平日 15:40、21:30 更新收盤資料，週六 10:00 再抓一次集保。
- 伺服器只綁 127.0.0.1，只有你自己的電腦打得開。
- 測試：`python -m unittest discover -s tests`

## 手機版盤後頁面

每次收盤更新後（程式開著時平日 15:40、21:30，或手動 `python tracker.py update`），會自動產生 `data/snapshot/index.html`：
一個單一網頁檔，資料和圖表都在檔案裡，不需要伺服器、不連外部 CDN，手機直的看。內容有持股卡片（大戶比、法人買賣超、點開看圖）、概念族群、產業排行。

- 手動產生：`python tracker.py snapshot`
- 看示範版面：`python tracker.py snapshot --demo-data`
- 加密碼：在 `config.json` 的 `snapshot.password` 填密碼，或設環境變數 `TRACKER_SNAPSHOT_PASSWORD`。設了密碼，檔案裡的資料是加密的，打開時要輸入密碼才看得到（可勾選「這台手機記住密碼」）。網頁放在公開網址時一定要設，而且用長一點的密碼。

### 放上網讓手機在外面也能開（建議：GitHub Pages，免費）

這幾步要你自己做，需要 GitHub 帳號：

1. 在 GitHub 新增一個 repository（例如 `tw-snapshot`）。免費方案的 Pages 需要 Public，所以下面第 4 步的密碼一定要設，公開的只有加密後的內容。
2. 這個 repository 的 Settings → Pages → Build and deployment 選 Deploy from a branch，分支 `main`、資料夾 `/ (root)`。
3. 把它 clone 到電腦，例如 `~/tw-snapshot`，並確認在那個資料夾裡 `git push` 可以直接推上去。
4. `config.json` 的 `snapshot` 改成：
   ```
   "password": "（你的密碼，或改用環境變數）",
   "copy_to": ["~/tw-snapshot"],
   "git_push": true
   ```
5. 跑一次 `python tracker.py update`。之後網址是 `https://你的帳號.github.io/tw-snapshot/`，第一次開要等 GitHub 部署一兩分鐘。

### 雲端自動更新版（GitHub Actions，電腦不用開著）

`.github/workflows/after-close.yml` 會在台北時間平日 15:45、21:40 和週六 10:00，在 GitHub 雲端執行 `python tracker.py ci`：
還原加密的歷史資料 → 抓收盤資料 → 產生加密頁面 → 發布到 GitHub Pages → 把歷史資料加密存回 `state/tracker.db.enc`。

需要的設定（repo 的 Settings）：
- Secrets and variables → Actions → **Secrets**：`TRACKER_SNAPSHOT_PASSWORD`＝頁面密碼（只有你知道）。沒設的話不會產生頁面。
- Secrets and variables → Actions → **Secrets**：`TRACKER_HOLDINGS`＝持股，例如 `8299,6770,8261,6719,6435,8081,SIMO:US`。一定要放 Secrets，不要放 Variables：公開 repo 的執行紀錄是公開的，Variables 的值會被印出來，Secrets 會被遮住。
- Pages → Build and deployment → Source 選 **GitHub Actions**。

公開 repo 裡別人看得到的：程式碼、族群清單、Actions 執行紀錄（只印每個步驟成功或失敗和資料筆數，不印股票代號）、加密的歷史檔，以及一個要密碼的頁面。持股清單和密碼不在公開內容裡。

注意（本機推送版）：
- 沒設密碼時程式不會推送 git，避免持股被公開。
- git 會保留舊版本，但每一版都是加密的。
- 自動更新要電腦在收盤後開著；沒開機那天手機看到的是上一次的資料（頁面頂端有標日期）。

## 改持股與族群

編輯 `config.json`：
- `holdings`：持股清單（美股加 `"market": "US"`）。
- `concept_groups`：概念族群與成分股，可自由增減。
- `big_holder`：大戶的定義（預設 400 張以上＝集保第 12～15 級）。

## 每個畫面用的資料

| 畫面 | 內容 | 來源 | 延遲 |
|---|---|---|---|
| 持股籌碼 | 400 張 / 1000 張大戶比、50 張以下散戶比、大戶人數、週變化 | 集保結算所「集保戶股權分散表」開放資料 | 每週一次（週五資料，週末公布）。官方只給最新一週，所以歷史從你第一次執行開始累積 |
| 持股籌碼 | 外資、投信、自營商買賣超，5 日／20 日累計，連買連賣天數 | 證交所 T86、櫃買中心三大法人明細 | 每日收盤後約 15:00～16:00 |
| 持股籌碼 | 價格 | 盤中用即時報價，盤後用收盤價 | 即時約數秒 |
| 族群即時 | 各概念族群平均漲跌、漲跌家數、成交金額、領漲股 | 證交所 MIS 公開即時報價 | 盤中每 20 秒更新，報價本身延遲數秒 |
| 產業排行 | 全市場（上市＋上櫃）各產業成交金額加權漲跌；上市類股指數漲跌 | 證交所／櫃買每日收盤行情、公司產業別、證交所類股指數 | 每日收盤後 |
| SIMO | 美股日線收盤 | Stooq 免費日線 | 每日 |

## 接上你自己的 Shioaji

`core/feeds.py` 裡有 `ShioajiFeed` 空殼。把你原本的大戶/散戶逐筆分類程式接進 `quotes()`（之後的 `big_orders()` 給第二階段用），再在 `config.json` 加 `"feed": "shioaji"`。金鑰請放你自己的環境變數，這個專案不存任何帳密。

## 檔案

```
tracker.py        指令入口
config.json       持股、族群、大戶定義
core/sources.py   各資料來源的抓取與解析
core/update.py    收盤後更新流程
core/analytics.py 大戶比、法人累計、族群排行、訊號
core/server.py    本機網頁伺服器與 API
core/feeds.py     即時報價來源（MIS／Shioaji 插槽）
web/index.html    儀表板
web/snapshot.html 手機版盤後頁面範本
core/snapshot.py  產生手機頁面與加密
data/tracker.db   累積的歷史資料（SQLite）
```

## 下一階段（規劃）

1. **趨勢追蹤**：大戶比連續增減週數、法人成本區（用法人買超日的收盤價加權）、價量與籌碼背離標記、週線級別的大戶比對股價走勢圖。
2. **大戶進場提醒**：把訊號門檻寫進 `config.json` 當規則（例如「400 張大戶週增 ≥ 0.5%」「投信連買 ≥ 3 日且 5 日買超 ≥ 股本 0.3%」「盤中族群平均漲幅 ≥ 3% 且持股落後」），符合就推播到 Telegram 或 Email。盤中大單需要逐筆資料，接你的 Shioaji 後才做得到。
3. **融資融券、借券賣出餘額**：證交所／櫃買公開資料，加到持股表（你常看的借券趨勢）。
4. **分點券商追蹤**：證交所買賣日報表有驗證碼，不適合自動抓；可行做法是付費資料源，或用你自己的券商 API。
5. **SIMO 機構持股**：SEC 13F 季報（每季一次，延遲約 45 天）。
6. **集保歷史回補**：手動匯入過去的股權分散 CSV，讓大戶趨勢一開始就有長期資料。
