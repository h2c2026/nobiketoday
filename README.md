# 今天不騎車

nobiketoday.qbicle.com.tw 的網站檔案與每日自動更新程式。

- `site/`：網站本體，Netlify 直接發布這個資料夾。
- `scripts/update_data.py`：抓最新行情，改寫 `site/index.html` 裡的資料。
- `scripts/update_news.py`：抓產業新聞 RSS，交給 Claude Haiku 5.5 挑選並寫繁體中文摘要（需要 GitHub Secret `ANTHROPIC_API_KEY`）。
- `.github/workflows/daily.yml`：每天台北時間清晨 6:00 自動執行上面的程式。

## 資料來源

| 項目 | 來源 | 頻率 |
|---|---|---|
| 匯率（美元、日圓、人民幣、歐元、越南盾、泰銖兌台幣） | ExchangeRate-API（open.er-api.com，免費版需標示來源） | 每個交易日 |
| LME 鋁現貨 | Westmetall | 每個交易日 |
| 布蘭特原油期貨 | Yahoo Finance（備援：美國聯準會 FRED） | 每個交易日 |
| 美國熱軋鋼捲期貨 | Yahoo Finance | 每個交易日 |
| 全球貨櫃運價 WCI | Drewry，經 DCN 每週轉載 | 每週四 |

某個來源抓不到時，該項目保留舊資料，其他照常更新。可到 GitHub 的 Actions 分頁看每天的執行紀錄。
