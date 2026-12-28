"""Data layer: Upstox Fundamentals API (read only) + local cache. Missing data stays None, never guessed."""
import csv, gzip, json, math, os, re, sqlite3, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = "https://api.upstox.com/v2/fundamentals/"
NEWS = "https://api.upstox.com/v2/news?"
UNIVERSE = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
SAME_SECTOR = {"Banks": "Bank", "IT-Software": "IT - Software", "Auto Ancillaries": "Auto Ancillary", "Automobiles": "Automobile", "Defence": "Aerospace & Defence",
               "Stock Broking": "Stock/ Commodity Brokers", "e-Commerce": "E-Commerce/App based Aggregator", "Capital Goods - Electrical Equipment": "Electric Equipment",
               "Hotels & Restaurants": "Hotel", "Cement": "Construction Materials", "Telecom-Service": "Telecommunication", "Castings": "Castings, Forgings & Fasteners",
               "Forgings": "Castings, Forgings & Fasteners", "Steel": "Steel & Iron Products"}  # Upstox names one sector in two ways
FINANCIAL = ("bank", "financ", "nbfc", "insurance", "lending")


class Stop(Exception):
    """A problem that affects every stock, so the run must end."""


def token():
    t = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    env = ROOT / ".env"
    if not t and env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("UPSTOX_ANALYTICS_TOKEN="):
                t = line.split("=", 1)[1].strip().strip("\"'")
    if not t:
        raise Stop("No token. Put your Upstox Analytics Token in the .env file (see README).")
    return t


def http_get(url, headers=None):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "nse-fundamental-team", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


class Upstox:
    def __init__(self, limits, db=None, get=http_get, sleep=time.sleep):
        self.limits, self.get, self.sleep, self.last = limits, get, sleep, 0.0
        if db is None:
            (ROOT / "data").mkdir(exist_ok=True)
            db = ROOT / "data" / "cache.db"
        self.db = sqlite3.connect(db)
        self.db.execute("CREATE TABLE IF NOT EXISTS cache(path TEXT PRIMARY KEY, ts REAL, body TEXT)")

    def fetch(self, isin, name, **params):
        """The response's data, or None when Upstox has nothing for this stock."""
        path = f"{isin}/{name}" + ("?" + urllib.parse.urlencode(params) if params else "")
        row = self.db.execute("SELECT ts, body FROM cache WHERE path=?", (path,)).fetchone()
        if row and time.time() - row[0] < self.limits["profile_cache_days" if name == "profile" else "cache_days"] * 86400:
            return json.loads(row[1])
        data = self._download(path)
        self.db.execute("REPLACE INTO cache VALUES(?,?,?)", (path, time.time(), json.dumps(data)))
        self.db.commit()
        return data

    def _download(self, path, base=API):
        head = {"Authorization": "Bearer " + token()}
        for attempt in range(4):
            wait = self.limits["seconds_between_calls"] - (time.monotonic() - self.last)
            if wait > 0:
                self.sleep(wait)
            self.last = time.monotonic()
            try:
                body = json.loads(self.get(base + path, head))
                if not isinstance(body, dict) or body.get("status") != "success":
                    raise Stop(f"Unexpected answer from Upstox for {path}")
                return body.get("data") or None
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise Stop(f"Upstox refused the token (HTTP {e.code}). Check that it was copied fully and has not expired. Upstox allows one per account, so if you make a new one, update every program that uses it.")
                if e.code in (400, 404, 422):
                    return None
                error = f"HTTP {e.code}"
            except (OSError, ValueError) as e:  # network trouble or broken JSON
                error = type(e).__name__
            if attempt < 3:
                self.sleep(20 * (attempt + 1))
        raise Stop(f"Upstox did not answer after 4 tries ({error}). Finished stocks are saved; run again to continue.")


def news(api, isins):
    """{isin: articles of the last 7 days}; never cached. Upstox takes 30 stocks a call and gives 100 articles a page."""
    out = {}
    for i in range(0, len(isins), 30):
        for page in range(1, 101):
            got = api._download(urllib.parse.urlencode(dict(category="instrument_keys", page_number=page, page_size=100,
                                                            instrument_keys=",".join("NSE_EQ|" + x for x in isins[i:i + 30]))), NEWS) or {}
            for key, items in got.items():
                out.setdefault(key.split("|")[-1], []).extend(items)
            if sum(map(len, got.values())) < 100:
                break
    return out


def universe(get=http_get):
    """{symbol: (isin, name)} of NSE company shares; INE isins leave out ETFs and bonds."""
    f = ROOT / "data" / "NSE.json.gz"
    if not f.exists() or time.time() - f.stat().st_mtime > 86400:
        try:
            raw = get(UNIVERSE)
        except OSError as e:
            raise Stop(f"Could not download the NSE stock list ({e}).")
        json.loads(gzip.decompress(raw))  # never replace a good file with a broken one
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(raw)
    return pick_companies(json.loads(gzip.decompress(f.read_bytes())))


def pick_companies(rows):
    return {r["trading_symbol"]: (r["isin"], r.get("name", "")) for r in rows
            if r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", "BE") and str(r.get("isin", "")).startswith("INE")}


def pledges():
    """Optional pledge.csv with columns symbol,pledge_pct (percent of promoter holding pledged)."""
    f = ROOT / "pledge.csv"
    if not f.exists():
        return {}
    with f.open(encoding="utf-8-sig", newline="") as h:
        out = {}
        for r in csv.DictReader(h):
            v = num(r["pledge_pct"])
            if v is None or not 0 <= v <= 100:
                raise Stop(f"pledge.csv: bad pledge_pct for {r['symbol']}")
            out[r["symbol"].strip().upper()] = v
        return out


def num(v):
    try:
        x = float(str(v).replace(",", "").replace("%", "").strip())
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def period(s):
    """'Mar 2026', '2026-03-31', '31-03-2026', 'FY26', 'Q2 FY27' -> (year, month). Unknown text -> None."""
    s = str(s or "").strip().lower()
    if m := re.fullmatch(r"(\d{4})-(\d{2})(-\d{2}.*)?", s):
        y, mo = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"\d{1,2}[-/](\d{1,2})[-/](\d{4})", s):
        y, mo = int(m[2]), int(m[1])
    elif m := re.fullmatch(r"(?:q([1-4])\s*)?fy\s*'?(\d{4}|\d{2})", s):
        q, y = int(m[1] or 4), int(m[2]) % 100 + 2000
        y, mo = (y, 3) if q == 4 else (y - 1, 3 + 3 * q)
    elif m := re.fullmatch(r"(?:\d{1,2}[\s-]+)?([a-z]{3})[a-z]*[\s,'-]*(\d{4}|\d{2})", s):
        y, mo = int(m[2]) % 100 + 2000, MONTHS.get(m[1], 0)
    elif re.fullmatch(r"20\d{2}", s):
        y, mo = int(s), 3
    else:
        return None
    return (y, mo) if 1 <= mo <= 12 else None


def series(rows, *names):
    """{(year, month): value} of the first row whose category starts with one of the names."""
    for want in names:
        for r in rows or []:
            if str(r.get("category") or r.get("particular") or "").replace("_", " ").strip().lower().startswith(want):
                pts = ((period(h.get("period")), num(h.get("value"))) for h in r.get("history") or [] if isinstance(h, dict))
                out = {p: v for p, v in pts if p and v is not None}
                if out:
                    return out
    return {}


def ratio(rows, *words):
    """(company, sector) of the ratio whose name, letters only, is one of the words."""
    for r in rows or []:
        if re.sub(r"[^a-z]", "", str(r.get("name", "")).lower()) in words:
            return num(r.get("company_value")), num(r.get("sector_value"))
    return None, None


def ratios(api, isin):
    """One call: enough for the Stock Finder's first cut."""
    k = api.fetch(isin, "key-ratios")
    return dict(pe=ratio(k, "pe")[0], pb=ratio(k, "pb")[0], roe=ratio(k, "roe")[0], roce=ratio(k, "roce")[0], roa=ratio(k, "roa")[0], npa=ratio(k, "netnpa")[0])


def profile(api, isin):
    p = api.fetch(isin, "profile") or {}
    return dict(p, sector=SAME_SECTOR.get(p.get("sector"), p.get("sector")))


def income(api, isin):
    for kind in ("consolidated", "standalone"):  # many companies have no subsidiaries, so no consolidated accounts
        q = (api.fetch(isin, "income-statement", type=kind, time_period="quarterly") or {}).get("income_statement")
        if series(q, "net profit"):
            break
    y = (api.fetch(isin, "income-statement", type=kind, time_period="yearly") or {}).get("income_statement")
    names = dict(sales="revenue", op="operating profit", profit="net profit")
    f = dict(kind=kind, **{f"q_{k}": series(q, n) for k, n in names.items()}, **{f"y_{k}": series(y, n) for k, n in names.items()})
    if len(f["q_sales"]) > 1 and len(set(f["q_sales"].values()) & set(f["y_sales"].values())) > 1:  # seen for insurers: whole years labelled as quarters
        f.update(q_sales={}, q_op={}, q_profit={})
    return f


def market_cap(f):
    t = ttm(f["q_profit"])
    return f["pe"] * t if f["pe"] and f["pe"] > 0 and t and t > 0 else None


def full_facts(api, isin, pledge=None, sector_pe=None):
    """sector_pe: {sector: PE of its middle company}, our own. Upstox's sector PE is not used: it gave 1.4 for IT."""
    f = {**ratios(api, isin), **income(api, isin)}
    cash = (api.fetch(isin, "cash-flow", type=f["kind"]) or {}).get("cash_flow")
    sheet = (api.fetch(isin, "balance-sheet", type=f["kind"]) or {}).get("history") or []
    hold = api.fetch(isin, "share-holdings")
    mf, other = series(hold, "mutual funds"), series(hold, "other dii")
    f.update(market_cap_cr=market_cap(f), y_cash=series(cash, "operating"),
             assets={p: v for r in sheet if (p := period(r.get("period"))) and (v := num(r.get("total_asset"))) is not None},
             liabilities={p: v for r in sheet if (p := period(r.get("period"))) and (v := num(r.get("total_liability"))) is not None},
             promoter=series(hold, "promoters"), fii=series(hold, "fii"), dii={p: mf[p] + other[p] for p in mf.keys() & other.keys()},
             sector=profile(api, isin)["sector"], pledge=pledge)
    f["sector_pe"] = (sector_pe or {}).get(f["sector"])
    both = f["assets"].keys() & f["liabilities"].keys()
    if f["market_cap_cr"] is None and f["pb"] and both:  # loss-making companies have no PE, so use price to book
        equity = f["assets"][max(both)] - f["liabilities"][max(both)]
        f["market_cap_cr"] = f["pb"] * equity if f["pb"] > 0 and equity > 0 else None
    f["financial"] = None if not f["sector"] else any(w in str(f["sector"]).lower() for w in FINANCIAL)
    return f


def back(p, months):
    n = p[0] * 12 + p[1] - 1 - months
    return n // 12, n % 12 + 1


def ttm(q):
    """Sum of the last four quarters, only if none is missing."""
    if not q:
        return None
    vals = [q.get(back(max(q), 3 * i)) for i in range(4)]
    return None if None in vals else sum(vals)


def versus_last_year(q, y):
    """(now, same months last year, label). Upstox may send only four quarters, so when last year's quarter
    is missing, this year so far is compared with: last full year minus the quarters of it that we have."""
    if not q:
        return None
    last = max(q)
    if back(last, 12) in q:
        return q[last], q[back(last, 12)], "latest quarter"
    end = max(y)[1] if y else 3  # month in which the company's year ends, mostly March
    if last[1] == end:
        return (y[last], y[back(last, 12)], "full year") if last in y and back(last, 12) in y else None
    n = (last[1] - end) % 12 // 3  # quarters finished since the year ended
    year_end = back(last, 3 * n)
    vals = [q.get(back(last, 3 * i)) for i in range(4)]
    if (last[1] - end) % 3 or None in vals or year_end not in y:
        return None
    return sum(vals[:n]), y[year_end] - sum(vals[n:]), f"{3 * n} months since {list(MONTHS)[end - 1].title()}"


def pct(pair):
    return (pair[0] / pair[1] - 1) * 100 if pair and pair[1] > 0 else None


def growth(s, months):
    """Percent change of the latest value over the same period `months` earlier; None from a zero or negative base."""
    old = s.get(back(max(s), months)) if s else None
    return pct((s[max(s)], old)) if old is not None else None
