# 台股融資增減日報

每個交易日 21:35 由 Claude 排程寫入 `trigger/run.txt` 觸發 GitHub Actions 執行 `report.py --today`（23:40 定時備援）：

- 範圍：上市＋上櫃個股（不含 ETF），成交值前 100、成交量前 100
- 篩選：融資佔股本 > 1%、收盤價 < 500 元、當日成交 > 5,000 張（爆量股同樣限收盤 < 500 元、成交 > 5,000 張）
- 排序：融資增減幅（融資增減 ÷ 前日融資餘額），增幅、減幅各前 20
- 另外：爆量上漲股（漲幅 > 5%、成交 > 5,000 張、量 ≥ 前5日均量 1.5 倍），附融資交叉比對，以及昨日爆量股的今日表現
- 輸出：`reports/YYYYMMDD/` 6 張圖＋`summary.md`＋`analysis.json`；最新一期見 `reports/latest.json`；執行狀態見 `reports/last_run.txt`

手動補跑：Actions →「融資增減日報」→ Run workflow（可填日期 YYYYMMDD）。

資料來源：臺灣證券交易所、證券櫃檯買賣中心。僅供參考，非投資建議。
