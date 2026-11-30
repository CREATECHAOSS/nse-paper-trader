# India ETF Paper Trader

[Open the paper dashboard](https://createchaoss.github.io/nse-paper-trader/) · [Automation runs](https://github.com/CREATECHAOSS/nse-paper-trader/actions/workflows/pages.yml)

Compare separately funded simulated books at ₹3 lakh, ₹10 lakh and ₹50 lakh. The default is the 50/50 Next 50 and midcap allocation. Each strategy has a plain-language rule, a historical comparison and a separate paper ledger.

## How it works

- **30 ETF and cash models** retain the original research rules and higher-risk follow-up. **Two synthetic futures proxies** track modeled leverage using the Nifty 50 total-return index. **Four official factor indices** are historical benchmarks with no paper orders.
- The paper books start with hypothetical cash after the **30 November 2026** session. A model's signal comes from a confirmed close. An eligible simulated fill uses the following verified session with modeled fees and slippage. All calculations use virtual accounts and publicly available market inputs. Simulated cash accrues at an assumed yield. Paper returns are before income tax.
- GitHub Actions checks the final NSE cash-market archive at approximately **19:17 India time**, with a second check around **21:13**. GitHub can delay scheduled jobs. Closed markets leave the prior session in place. Missing or unverifiable archives freeze the affected book or retain the last valid publication. There is no intraday feed.
- Historical graphs are monthly summaries of research replays and can have different starting dates. The comparative table uses each report's stated history. Live paper graphs and fills are separate from this historical evidence. The results are a practice simulation and can differ from executable broker prices.
- The strategy guide maps the strongest and weakest complete years, deepest observed month-end drawdown and recovery, and selected market events when the series covers them. Choose a turning point or calendar year to highlight its interval. Monthly markers can miss losses that occurred between month-end observations. The daily maximum drawdown remains in the comparison table.

The public data file contains hypothetical holdings, simulated fills, and derived research summaries. Raw price archives and research inputs stay outside the published artifact. The site has no broker credentials, order route or personal account connection.

## Run locally

With Python 3.12 or newer:

```sh
python -m pip install -r requirements.txt
python -m http.server 8000
```

Open [the local dashboard](http://localhost:8000/) to use the committed snapshot. To refresh it with network access and either a local research seed or the hosted bootstrap:

```sh
python scripts/refresh.py
```

The refresh downloads or stages historical seed data under `.runtime`, checks the calendar and official archive, rebuilds accounts deterministically, and validates the JSON snapshot before publishing. On a fresh checkout it can fetch the historical seed. The hosted workflow uses an immutable copy of that seed in repository Action secrets and fetches official new sessions directly.

### Sources

[NSE cash-market daily reports](https://www.nseindia.com/all-reports) · [Nifty Indices historical data](https://www.niftyindices.com/reports/historical-data) · [Zerodha transaction-cost reference](https://zerodha.com/charges/)
