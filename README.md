# NSE Fundamental Team

Six agents that read company accounts for NSE stocks. Fixed rules, no AI cost, no orders.

> **Personal use only.** This is the owner's private study tool. It is not investment advice or a recommendation to anyone, and its results are not published here. The verdicts are labels from fixed rules, not buy, sell or hold calls.

| Agent | Job |
|---|---|
| Stock Finder | Scans every NSE company by itself: size, sales growth, profit growth, ROCE/ROE |
| Results Analyst | Sales, profit and margin against the same time last year; 3-year growth |
| Balance Sheet Analyst | ROCE, liabilities against equity, profit turning into cash. Banks and finance companies get ROE and ROA instead |
| Ownership Analyst | Promoter, FII and DII change in a year; pledge |
| Valuation Analyst | Low / base / high against today's price, every assumption shown |
| Fundamental Head | Strong / Okay / Weak / No data |

Strong needs good results **and** a good balance sheet, with nothing weak. Results over 155 days old or missing evidence give No data. Pledge above 20% gives Weak.
The limits in `limits.json` are the builder's starting values and are not backtested. Edit them there.

## Set up (Windows, Python 3.10+, nothing to install)

1. Use your Upstox **Analytics Token** (Developer Apps page, Analytics tab). It is free, read-only and lasts one year. Upstox allows **one per account**: if another program already uses one, use that same token, do not make a new one. Do not use a trading token.
2. Copy `.env.example` to `.env` and paste the token after `UPSTOX_ANALYTICS_TOKEN=`. Never paste it in a chat or commit it.
3. `python run.py probe RELIANCE` shows which fields Upstox really gives. Do this first.

## Use

    python run.py find                      scan all NSE, then judge the shortlist
    python run.py find --limit 100          short trial
    python run.py check TCS INFY            judge stocks you choose
    python run.py check --file picks.txt    judge a TradingView-style list (NSE:TCS,NSE:INFY)

Results: `out/find.html`, `out/find.json`, `out/check.html`, `out/check.json`.
Answers are kept 7 days, so a stopped scan continues where it left off.

Run by itself on weekdays at 7:10 pm:

    schtasks /Create /TN "NSE Fundamental Team" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 19:10 /TR "python \"C:\path\to\run.py\" find"

## Connect another engine (gateway)

`gateway.py` lets another program on the same PC read the saved verdicts. It never uses the internet or the token, never changes anything, and gives "No data" instead of an error when a stock is not judged, a file is broken or the result is over 7 days old.

    import importlib.util
    spec = importlib.util.spec_from_file_location("nse_fund_gateway", r"C:\path\to\nse-fundamental-team\gateway.py")
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)

    gateway.fund_vote("NSE_EQ|INE467B01029")   # or "TCS"
    # {"verdict": "Strong", "why": [...], "made_at": "...", "votes": {...}}

Load it by path as shown, because plain names such as `agents` can clash with the other engine's own files.
To judge the other engine's stocks, let it write them to a text file and run `python run.py check --file picks.txt` before it reads the votes.

## Limits you must know

- Upstox gives no separate debt figure, so all liabilities (suppliers included) are compared with equity.
- Upstox gives no pledge. Put `symbol,pledge_pct` rows in `pledge.csv`; without it every stock says "Pledge not checked".
- Market cap is PE x last four quarters' profit, so loss-making companies are skipped by the finder.
- ASM/GSM, auditor remarks, related-party deals and bank bad loans are not checked.
- Upstox's standard limit is 2,000 calls in 30 minutes, so the program makes one a second. A first full scan can take 1 to 2 hours.

## Design choices

Upstox was chosen over NSE's website (no documented download API) and paid data vendors (extra cost). The team idea comes from an "AI Wall Street desk" guide; its US filings, news and paper-trading parts were left out.

The report page uses the [Tabler](https://github.com/tabler/tabler) style sheet (MIT), loaded from jsDelivr; without internet it still works with plainer styling.

Tests, using made-up companies only: `python -m unittest discover -s tests`
