# 台股融資增減日報

每個交易日晚上（台北 22:10，23:40 補跑）由 GitHub Actions 自動執行 `report.py`：

- 範圍：上市＋上櫃個股（不含 ETF），成交值前 100、成交量前 100
- 篩選：融資佔股本（今日融資餘額 ÷ 發行張數）> 1%
- 排序：融資增減幅（融資增減 ÷ 前日融資餘額），增幅、減幅各前 20
- 輸出：`reports/YYYYMMDD/` 4 張圖＋`summary.md`；最新一期見 `reports/latest.json`；執行狀態見 `reports/last_run.txt`

手動補跑：Actions →「融資增減日報」→ Run workflow（可填日期 YYYYMMDD）。

資料來源：臺灣證券交易所、證券櫃檯買賣中心。僅供參考，非投資建議。
