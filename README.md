# Closing Bell — ASX Daily Brief

An end-of-day ASX dashboard. It ranks the largest daily moves and builds a
formula-based momentum watchlist from a screened set of liquid ASX equities.
The dashboard does not place trades or make personalised recommendations.

## Run locally

From the project directory:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python asx-dashboard/server.py
```

Open [http://127.0.0.1:8766](http://127.0.0.1:8766). If that port is occupied,
set `ASX_DASHBOARD_PORT` to another available local port before starting the
server. Keep the process running for its scheduled refresh after 4:20 pm
Australia/Sydney time on weekdays. Failed scheduled refreshes retry every
30 minutes; manual refreshes are rate-limited to one attempt per 15 minutes.

The latest successful snapshot is stored in `asx-dashboard/data/latest.json`.
Two most recent trading sessions are available from the session tabs, while
dated snapshots are archived in `asx-dashboard/data/history/`. If data
retrieval fails, the app keeps showing cached data and reports the error.
The **All ASX companies** tab searches a SQLite index of ASX equities and
shows available end-of-day pricing and risk metrics. The index is refreshed
with the market snapshots and stored at `asx-dashboard/data/asx_stocks.sqlite3`.

The local scheduler only runs while the Python server process is running. For a
public deployment, the host must keep this process alive and expose its port;
set `ASX_DASHBOARD_HOST=0.0.0.0` and let the host supply `PORT`. The Yahoo
Finance data terms must also allow the intended public display.

## Publish with GitHub Pages

The static publishing workflow in `.github/workflows/pages.yml` builds the
latest two sessions and deploys them to GitHub Pages. It runs on weekdays at
07:30 UTC (after the ASX close in both Australian time zones) and can also be
started manually from GitHub Actions. Scheduled runs can be delayed by GitHub;
if a data build fails, the current published site remains unchanged.

For GitHub's free Pages tier, create a public repository dedicated to this
dashboard and copy the contents of `asx-dashboard/` into its root, including
the `.github` directory. This avoids publishing unrelated workspace files.
Then set **Settings → Pages → Build and deployment → Source** to **GitHub
Actions**, and run **Publish ASX Closing Bell** once from the Actions tab. The
deployed URL will be shown in that workflow run and will look like
`https://<account>.github.io/<repository>/`.

The public deployment is static: visitors can switch sessions, but the refresh
button is replaced with a daily-update label. The workflow exports the SQLite
company index to `data/stocks.json` so the all-company search also works on
GitHub Pages. It rebuilds both sessions and the company index, and only deploys
after a successful build. Check the market-data provider's terms before
publishing; this workflow does not itself grant redistribution rights.

## Data and methodology

- Prices and screening data come from Yahoo Finance through the community
  `yfinance` Python package. Data can be delayed, corrected, missing, or
  unavailable; this is not an exchange-certified feed.
- The all-company lookup uses Yahoo Finance's ASX equity listings without the
  daily ranking's liquidity thresholds. Some companies may not have recent
  price history, and coverage depends on the provider's listing data.
- Daily leaders, laggards, and the momentum watchlist remain screened to ASX
  equities above A$0.10, with average daily volume above 100,000 shares and
  market capitalisation above A$100 million. Their “top five” labels apply
  only within that disclosed liquid subset.
- Leaders and laggards are ranked by the latest completed daily close versus
  the preceding close. The dashboard avoids treating an unfinished trading
  session as the daily close.
- “Risk” is the annualised standard deviation of the last 20 daily returns.
  The momentum score combines 20- and 60-day returns, trend, turnover and a
  volatility penalty. It is a transparent screening heuristic, not a forecast.
- Turnover is estimated as closing price multiplied by reported daily volume.
- Market data is for personal exploration. Check the provider's terms and
  obtain appropriately licensed data before redistributing or using it
  commercially.

## Bedrock / AI

The dashboard runs without Bedrock and makes no model calls. The rankings are
computed from market data and fixed formulas, rather than AI-generated
predictions. This avoids consuming your Bedrock token quota or incurring model
charges. `experiment.py` remains a separate chat experiment.
