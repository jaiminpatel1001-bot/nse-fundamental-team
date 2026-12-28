# Charlie's Team

Named in honour of the investor Charlie Munger; not connected to him, his family or his companies.

Ten agents that read company accounts for NSE stocks. Fixed rules, no AI cost, no orders.

> **Personal use only.** This is the owner's private study tool. It is not investment advice or a recommendation to anyone, and its results are not published here. The verdicts are labels from fixed rules, not buy, sell or hold calls.

| Agent | Job |
|---|---|
| Stock Finder | Scans every NSE company by itself: size, sales growth, profit growth, ROCE/ROE |
| Results Analyst | Sales, profit and margin against the same time last year; 3-year growth. Not good if a recent quarter was a loss, or if net profit rose while profit before tax fell |
| Balance Sheet Analyst | ROCE, liabilities against equity, profit turning into cash. Not good if liabilities to equity rose by more than 0.5 in a year. Banks and finance companies get ROE, ROA and net NPA instead |
| Ownership Analyst | Promoter, FII and DII change in a year; pledge |
| Valuation Analyst | PEG first (PE divided by 3-year profit growth: 1 or less is good, above 2 is weak), then low / base / high against today's price, every assumption shown |
| Fundamental Head | Strong / Okay / Weak / No data |
| Theme Scout | Reads each company's business description and tags it: nuclear, aerospace and defence, semiconductor and others in `themes.json` |
| Sector Demand Analyst | Finds themes and sectors where sales are rising and speeding up, with the PE and PEG of each group's middle company |
| Emerging Player Finder | Smaller companies (₹1,000 to 20,000 crore) growing 25%+ and faster than their group's middle company and their own last year |
| News Watcher | Headlines of the last 7 days for every judged stock, from the Upstox News API, marked risk, watch or good by fixed words, with the link. Never changes a verdict |

Strong needs good results **and** a good balance sheet, with nothing weak. Results over 155 days old or missing evidence give No data. Pledge above 20% gives Weak.
The limits in `limits.json` are the builder's starting values and are not backtested. Edit them there.

## Set up (Windows, Python 3.10+, nothing to install)

1. Use your Upstox **Analytics Token** (Developer Apps page, Analytics tab). It is free, read-only and lasts one year. Upstox allows **one per account**: if another program already uses one, use that same token, do not make a new one. Do not use a trading token.
2. Copy `.env.example` to `.env` and paste the token after `UPSTOX_ANALYTICS_TOKEN=`. Never paste it in a chat or commit it.
3. `python run.py probe RELIANCE` shows which fields Upstox really gives. Do this first.

## Use

    python run.py find                      scan all NSE, then judge the shortlist
    python run.py find --limit 100          short trial
    python run.py find --file nifty500.txt  scan only a list of symbols (also works with emerging)
    python run.py emerging                  themes, hot sectors and emerging players
    python run.py check TCS INFY            judge stocks you choose
    python run.py check --file picks.txt    judge a TradingView-style list (NSE:TCS,NSE:INFY)

Results: `out/find.html`, `out/find.json`, `out/emerging.html`, `out/emerging.json`, `out/check.html`, `out/check.json`.
Answers are kept 7 days, so a stopped scan continues where it left off.

Run by itself on weekdays at 7:10 pm:

    schtasks /Create /TN "Charlies Team" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 19:10 /TR "python \"C:\path\to\run.py\" find"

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

## Sector stages

- **Emerging:** the middle company grows sales 15%+, at least half the companies do too, and growth is 5+ points faster than last year.
- **Growing:** same, but not speeding up.
- **Early:** the group as a whole is not there yet, but two or more companies are growing 25%+ and speeding up.
- **Slow**, or **Too few** when under 3 companies could be measured.

To add a theme, add a line to `themes.json` with the words to look for. Avoid single words with other meanings ("wafer" also finds biscuit makers).

## Limits you must know

- Emerging stages measure sales already reported. They do not predict demand, and order books and government policy are not read, and news never changes a stage or a verdict.
- PEG uses past profit growth, not a forecast. Losses and shrinking profit have no PEG, and growth above 40% a year is never graded good, because a low starting year makes PEG look too cheap. PE can be up to 7 days old (`cache_days`).
- A group's PE and PEG leave out companies without one, companies with sales under ₹100 crore, and groups with fewer than 3 usable companies.
- A sector's PE is that of its middle company in our own last `emerging` run (whole NSE or a `--file` list, not a `--limit` trial) (kept 30 days), because Upstox's sector PE is not usable (it gave 1.4 for IT). Until that run there is no low/base/high range, and PEG alone decides.
- PEG is not graded good when equity jumped over 25% in a year beyond profit: new shares or a merger bought part of the growth. EPS is not used because Upstox does not adjust old years for bonus shares.
- Upstox's revenue includes other income, its "operating profit" is profit before tax, and net profit is before the minority share.
- A theme word in the description does not say how much of the company's sales comes from it. The page shows the matching words so you can judge.
- `emerging` reads every company, so the first run can take 5 to 6 hours. Run it on a weekend; it can be stopped and continued.
- Upstox gives no separate debt figure, so all liabilities (suppliers included) are compared with equity.
- Upstox gives no pledge. Put `symbol,pledge_pct` rows in `pledge.csv`; without it every stock says "Pledge not checked".
- Market cap is PE x last four quarters' profit, so loss-making companies are skipped by the finder.
- Insurance companies give No data: Upstox sends whole years labelled as quarters for them.
- A group's PEG below half the good limit is shown with a "?", because a very low profit three years ago makes it look too cheap.
- News covers only what Upstox publishes, in the last 7 days. Company filings on NSE and BSE and result dates are not read. Labels come from words in the headline and can be wrong, so open the link.
- ASM/GSM, auditor remarks, and related-party deals are not checked.
- Upstox's standard limit is 2,000 calls in 30 minutes, shared by every program on the account, so this one makes a call every 1.5 seconds (1,200 in 30 minutes) and leaves the rest. A first full `find` can take 2 to 3 hours.

## Design choices

Upstox was chosen over NSE's website (no documented download API) and paid data vendors (extra cost). The team idea comes from an "AI Wall Street desk" guide; its US filings and paper-trading parts were left out.

The report page uses the [Tabler](https://github.com/tabler/tabler) style sheet (MIT), loaded from jsDelivr; without internet it still works with plainer styling.

Tests, using made-up companies only: `python -m unittest discover -s tests`
