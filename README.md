# 台股融資增減日報

每個交易日 21:35 由 Claude 排程寫入 `trigger/run.txt` 觸發 GitHub Actions 執行 `report.py --today`（23:40 定時備援）：

- 範圍：上市＋上櫃個股（不含 ETF），成交量前 100（2026/11/30 起取消成交值前 100 的兩張圖）
- 篩選：融資佔股本 > 1%、收盤價 < 500 元、當日成交 > 5,000 張（爆量股同樣限收盤 < 500 元）
- 排序：融資增減幅（融資增減 ÷ 前日融資餘額），增幅、減幅各前 20
- 另外：爆量上漲股（漲幅 > 5%、成交 > 1,500 張、量 ≥ 前5日均量 1.5 倍），附融資交叉比對，以及昨日爆量股的今日表現
- 輸出：`reports/YYYYMMDD/` 圖片＋`summary.md`＋`analysis.json`；最新一期見 `reports/latest.json`；執行狀態見 `reports/last_run.txt`

- 訊號回測追蹤（`signals.py`）：每天用累積資料重算 12 個「隔天跑贏／跑輸大盤」訊號，和 `data/signals_baseline.json`（2026/11/29 的結論）比較，標出「轉弱／近期轉向／翻轉」的訊號；另列今天出現這些訊號的股票（第 5、6 張圖）
- 原始資料：每天另存上市＋上櫃全部個股的行情與融資到 `data/margin/YYYYMMDD.csv`（Excel 可直接開），供日後分析
- 補存過去資料：修改 `backfill_trigger/range.txt`（起日 迄日），或 Actions →「補存融資原始資料」

手動補跑：Actions →「融資增減日報」→ Run workflow（可填日期 YYYYMMDD）。

資料來源：臺灣證券交易所、證券櫃檯買賣中心。僅供參考，非投資建議。

# 集保大戶週報

每週六中午由 Claude 排程寫入 `weekly_trigger/run.txt` 觸發 GitHub Actions 執行 `weekly.py`（週六 14:10 定時備援）：

- 範圍：上市市值前 200、上櫃市值前 200（個股，不含 ETF／DR），扣除最近 5 個交易日日均量 < 3,000 張
- 大戶：集保 400 張以上；主排序「張數÷股本」（大戶增減股數 ÷ 集保總股數），增加、減少各前 20；參考欄「張數÷日均量」
- 另外：同一批前 20／後 20 改依本週融資增減幅排序（大戶增加＋融資減少＝偏多觀察；大戶減少＋融資增加＝偏空觀察）
- 輸出：`reports/weekly/YYYYMMDD/` 4 張圖＋`summary.md`＋`analysis.json`；最新一期見 `reports/weekly/latest.json`；執行狀態見 `reports/weekly/last_run.txt`

手動補跑：Actions →「集保大戶週報」→ Run workflow（可填集保資料日期 YYYYMMDD）。

# 盤前新聞整理

每個交易日 07:56 由 Claude 排程寫入 `news_trigger/run.txt` 觸發 GitHub Actions 執行 `news.py`（08:20 定時備援）：

- 時間範圍：上一個台股交易日 13:30 收盤 ～ 當天 08:00（週一＝上週五收盤起；連假後從最後交易日收盤起）；台股休市日不整理
- 來源：鉅亨網、Yahoo 奇摩股市、Google 新聞、CNBC、MarketWatch、Investing.com；另附主要指數／匯率／商品行情
- 輸出：`reports/news/YYYYMMDD/headlines.md`（原始清單）、`markets.json`；Claude 分類整理後寫回 `digest.md` 並傳到手機

# 開盤漲跌分布

每個交易日 08:50 由 Claude 排程寫入 `opening_trigger/run.txt` 觸發 GitHub Actions 執行 `opening.py`：

- 08:55 前選好：前一交易日上市＋上櫃個股（不含 ETF）成交張數前 30 名（來源 `data/margin/前一交易日.csv`）
- 09:00 開盤後每 2 秒向證交所即時行情抓開盤價，30 檔到齊就出圖（最晚 09:01:00；未成交的另外列出，漲跌停鎖住以漲跌停價計）
- 分組（開盤價 vs 昨收）：≥+4%｜+2～+4%｜+0.5～+2%｜−0.5～+0.5%｜−2～−0.5%｜−4～−2%｜≤−4%
- 輸出：`reports/opening/YYYYMMDD/` 圖＋`result.json`；最新一期 `reports/opening/latest.json`；狀態 `reports/opening/last_run.txt`

# 權證籌碼日報

每個交易日 16:31 由 Claude 排程寫入 `warrant_trigger/run.txt` 觸發 GitHub Actions 執行 `warrant.py`（18:40 定時備援）：

- 想回答：今天市場透過權證「大買／大賣」了哪些股票（上市＋上櫃個股）
- 偏多／偏空：自營商（避險）買賣超金額（張數×收盤價）排名前 20，只列當天權證總成交 ≥ 100 萬元的股票；附認購／認售權證成交金額
  （投資人買認購、賣認售 → 券商買股票避險；反之賣股票。股價大漲大跌時避險也會調整，數字會被放大，漲跌 ≥3% 會標註）
- 成交熱度：每檔股票所有認購（含牛證）、認售（含熊證）權證成交金額加總，各前 20
- 輸出：`reports/warrant/YYYYMMDD/` 2 張圖＋`summary.md`＋`analysis.json`；最新一期 `reports/warrant/latest.json`；狀態 `reports/warrant/last_run.txt`（OK / HOLIDAY / NOT_READY / ERROR）
- 原始資料：`data/warrant/YYYYMMDD.csv`

手動補跑：Actions →「權證籌碼日報」→ Run workflow（可填日期 YYYYMMDD）。

# 每日盤勢彙整頁（Claude 網頁）

`dashboard/build.py` 把最近 5 個交易日的爆量上漲股、融資增幅／減幅排行、盤前新聞整理，以及最近 5 週的集保大戶週報，彙整成 `dashboard/data.json`
（只讀 repo 內的 reports/ 與 data/margin/，不連網）。Claude 排程每個交易日 08:2x 與 22:0x 執行它，
並把 data.json 發布到 Claude 網頁「每日盤勢彙整」（頁面程式：`dashboard/index.html`）。

# 月線乖離率校正（每週）

每週六 10:00 GitHub Actions 執行 `dashboard/bias_calib.py`：用 `data/margin/` 全部歷史資料回測月線（20 日）乖離率
（股票池：5 日均量 > 3,000 張、收盤 < 500 元），依各乖離區間之後 5 日的超額報酬給分，存到 `data/bias_calib.json`
（含最近 26 週的給分紀錄）。「每日盤勢彙整」頁面的偏多／偏空評分直接使用這份給分。手動執行：Actions →「月線乖離率校正」。

# 強勢股（彙整頁「強勢股」區段）

`dashboard/strong.py`，由 `dashboard/build.py` 每次產生頁面資料時一起計算。
- 條件：10 日均量 ≥ 1,000 張、收盤 ≥ 10 元；月線比 5 天前高 ≥ 0.5%、季線比 5 天前高；月線在季線之上。
- 依月線乖離分三組，各列前 20：月線附近（−3%～+3%，依離月線遠近）、站上月線（+3%～+10%，依季線斜率）、強勢遠離（+10% 以上，依季線斜率）。
- 標籤：「過熱」＝月線乖離 ≥ 20%；「融資大增」＝當天融資增幅 ≥ 5%。
- 2026/08～11 回測：三組 5／10 日平均超額報酬約 0～+1.8%，中位數多為負、勝率 40～48%，訊號偏弱，僅供觀察。

# 主力買賣超（籌碼「主力買賣超」）

`mainforce.py` ＋ `.github/workflows/mainforce.yml`：每個交易日 19:05（20:35 補抓）從富邦證券網站「主力進出」公開頁面，
抓 10 日均量 ≥ 1,000 張、收盤 ≥ 10 元個股（約 500 檔）的前 15 大買超／賣超分點合計（近一日、近五日），
存成 `data/mainforce/YYYYMMDD.json`（只留 10 天）。每秒約 1 次請求，約 15 分鐘。
頁面依「主力買超 ÷ 10 日均量」排前 20（主力買超 ≥ 300 張），21:35 融資日報更新頁面時一起顯示。
賣超榜（2026-12-27 加入）用同一份資料、同樣門檻（主力賣超 ≥ 300 張），一樣排前 20；`strong.mainforce()` 的 s1、s5 是賣超，d1、d5 是買超。
多空分區計分：買超 1 日、5 日各 +1，賣超 1 日、5 日各 −1。

# 盤中均量比與權證成交熱度（彙整頁「盤中」區段）

`intraday.py` ＋ `.github/workflows/intraday.yml`，由 Claude 排程在交易日 09:54、10:54、11:54、12:54、13:33 觸發（約 5 分鐘算完）。
- 均量比：10 日均量 ≥ 1,000 張、收盤 ≥ 10 元個股；預估全日量＝累計量 ÷ 量能曲線比例；÷ 前 5／10／20 日均量；上漲、下跌各前 20。
- 量能曲線：預設值在 intraday.py，每次執行用 data/intraday/ 的盤中快照與當天最終成交量自動校正（data/intraday_curve.json，3 天以上才採用）。
- 權證成交熱度：前一交易日有成交的權證，盤中累計量 × 現價 ≈ 成交金額，依標的加總，認購、認售各前 20。

# 注意／處置股（彙整頁「處置」區段）

`disposal.py`，每天隨融資增減日報（report.yml）更新；`.github/workflows/disposal.yml` 可手動補算。
- 資料：證交所「公布注意股票」「處置股票」、櫃買中心「注意股」「處置股」（官方公告）。
- 第 1 款門檻依 2026/12/18 新制（上市、上櫃都是 6 日累積漲跌幅超過 35%、與全體平均差距 30% 以上，價差條件已刪除）；
  6 日累積漲跌幅＝每日漲跌幅相加（官方算法）。備註欄的門檻價是估計值，沒有比對同類股平均。
- 處置條件（2026/8/10 起，12/18 沿用）（連續 3 日第 1 款、連續 5 日、10 日內 6 日、30 日內 12 日；第 1～8 款），
  已處置過的注意紀錄不重複計算，標記「已達標準」「明天可能處置」「接近處置」。僅供參考。
- 存檔：data/notice/（每日注意股，60 天）、data/disposal/（每日結果，10 天）。

# 布林選股（彙整頁「布林選股」區段）

`dashboard/bsel.py`，由 `dashboard/build.py` 每次產生頁面資料時一起計算。
- 條件：收盤價 10～150 元、最近 10 日平均成交量 > 2,000 張；布林通道＝20 日均價 ± 2 個標準差（未還原除權息，可融資個股）。
- 分三類：上軌 −1%～+5%（收盤 ÷ 上軌 − 1）、月線 ±5%（收盤 ÷ 月線 − 1）、下軌 +1%～−5%（收盤 ÷ 下軌 − 1）；通道窄時可能同時屬於兩類。

# 強勢漲停（彙整頁「強勢股 → 強勢漲停」分頁）

`dashboard/strong.py` 的 `limitup()`，由 `dashboard/build.py` 產生頁面資料時一起計算。
- 條件：當天漲停（漲幅 ≥ 9.5%）、前 20 日漲幅 ≥ 20%（漲停前一天收盤 ÷ 21 個交易日前收盤）、20 日均量 ≥ 1,000 張、收盤 ≥ 10 元；依前 20 日漲幅排序。
- 當天還沒有收盤資料時，用盤中均量比的即時報價（reports/intraday/latest.json 的 kq）先算，標「盤中暫定」；收盤後改用 data/margin 正式資料。
- 融資佔股本用前一天的數字（融資晚上才公布）。

# 長期策略回測（一次性）

`longbt.py`＋`.github/workflows/longbt.yml`：用 Yahoo Finance 日線（還原權息，2021/10～）重跑彙整頁「回測」上的策略，
結果存到 `reports/longbt/result.json`、`summary.md`。寫入 `longbt_trigger/run.txt` 或手動 Run workflow 觸發（約 5 分鐘）。
頁面上的回測數字是 2026/12/20 這次的結果，直接寫在 `dashboard/index.html` 裡（不會自動更新）。

## 每天存 5 分 K（回測用）

`k5daily.py` ＋ `.github/workflows/k5daily.yml`，每個交易日 15:23 由 GitHub 定時執行（20:53 補抓），
把最近 20 日平均成交值前 300 名、加上最近 60 日平均成交量大於 2000 張的個股的 5 分 K 存到 `data/k5/YYYYMMDD.json.gz`；漏掉的日子 7 天內會自動補。結果看 `reports/k5/daily_last_run.txt`。

# 高殖利率（彙整頁「高殖利率」區段）

`yields.py`＋`.github/workflows/yield.yml`（每週六由 Claude 排程觸發）抓資料存到 `data/yield/YYYYMMDD.json`；`dashboard/highyield.py` 由 `dashboard/build.py` 計算三種清單，各取前 30。
- 全部：收盤 ≥ 10 元、20 日均量 ≥ 500 張。
- 穩健：再加上配發率（殖利率 × 本益比）≤ 100%、最近 5 個股利年度都配現金、市值 ≥ 50／100／300 億（頁面切換，預設 100 億）。
- 穩健＋成長：再加上近 3 個月營收、近四季 EPS 都比一年前高（一年前虧損轉盈也算）。
- 殖利率只算現金股利：交易所公布值含股票股利（1 股算 10 元），用除權息參考價拆開，並換算成配股後的股數；上市配股再用實際增加的發行張數核對，排除現金增資。
- `data/yield/hist.json`：過去 5 個年底的殖利率（只抓一次；刪掉會重抓，約 10 分鐘）。
- 任何一項抓不到就回報 ERROR、不存檔，頁面保留上一次的資料（`reports/yield/last_run.txt` 第 3 行起寫哪一項失敗）。

# 主力紅包（彙整頁「籌碼 → 主力買超 → 主力紅包」）

`redpack.py`，每天隨融資增減日報（report.yml，21:35）更新；`.github/workflows/redpack.yml` 可手動補算。
- 條件：13:25 還沒漲停、13:30 最後一盤才收漲停，且當天投信買超 ÷ 成交量 ≥ 5%。
- 範圍：`data/k5/` 有存 5 分 K 的熱門股（約 450 檔）。投信買賣超是全天合計，不能證明是最後一盤買的。
- 隔天自動補上：開盤、收盤漲跌%，以及 09:00～10:30 最高、最低價從先發生的走到後發生的漲跌%（負數＝先高後低）。
- 跌停版（同一頁下方）：條件相反，13:25 還沒跌停、最後一盤才收跌停，且投信賣超 ÷ 成交量 ≥ 5%；存在 `data/redpack.json` 的 `dn`。
- 存檔：`data/redpack.json`（全部紀錄）、`data/trust/`（每日投信買賣超張數，120 天）；狀態 `reports/redpack/last_run.txt`。

# 漲跌停打開（彙整頁「技術線型 → 漲跌停打開」）

`lockopen.py`，每天隨收盤行情（afternoon.yml，14:47）更新；`.github/workflows/lockopen.yml` 可手動補算（寫入 `lockopen_trigger/run.txt`）。
- 只列當天鎖住漲停（跌停）後被打開過、收盤又鎖回去的股票，當天成交量 ≥ 1,000 張。
- 用 5 分 K 統計：收在漲停價＝鎖住；之後最低價低於漲停價＝打開；連續幾根都打開算 1 次，中間至少一整根都鎖著，再打開才算下一次。
- 5 分 K 先用 `data/k5/`，沒存到的股票另外抓 Yahoo；抓不到的記在 `miss`，之後 5 個交易日內會再補。
- 存檔：`data/lockopen.json`（20 個交易日）；狀態 `reports/lockopen/last_run.txt`。

# 公司介紹（彙整頁「？」按鈕）

- `data/company/company.json`：上市櫃公司介紹（族群＋重點），發布到彙整頁當 `company.json`，按「？」直接顯示；格式 `{updated, n, c:{代號:[族群,[重點…],1=轉型中或資料較少]}}`
- `data/company/raw.json`：`company.py` 抓的官方資料（公開資訊觀測站主要經營業務、產業價值鏈位置）；寫入 `company_trigger/run.txt` 觸發，只補抓還沒有的公司
- 每日更新只發布 `data.json`、`kline.json`，不會動到 `company.json`；沒收錄的新公司，頁面會請 Claude 當場整理
