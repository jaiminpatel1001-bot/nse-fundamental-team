"""Fixed rules, no AI. Every agent returns (verdict, [reasons]); verdict is good / mixed / weak / no data."""
import re
from calendar import monthrange
from datetime import date
from statistics import median

from source import back, growth, pct, ttm, versus_last_year


def grade(checks):
    """checks: 1 good, 0 middle, -1 weak, None unknown."""
    if -1 in checks:
        return "weak"
    if None in checks:
        return "no data" if all(c is None for c in checks) else "mixed"
    return "good" if all(c == 1 for c in checks) else "mixed"


def band(v, good, weak, text, high_is_good=True):
    if v is None:
        return None, text.format("not available")
    s = 1 if high_is_good else -1
    return (1 if v * s >= good * s else -1 if v * s < weak * s else 0), text.format(f"{v:.1f}")


def results_analyst(f, L):
    sales, profit = versus_last_year(f["q_sales"], f["y_sales"]), versus_last_year(f["q_profit"], f["y_profit"])
    s, p = pct(sales), pct(profit)
    if not profit or s is None:
        return "no data", ["Sales or profit for the same months last year not available"]
    why = [f"Sales {s:+.1f}% on the same time last year ({sales[2]})"]
    if f["q_profit"][max(f["q_profit"])] <= 0:
        return "weak", why + ["Latest quarter is a loss"]
    why.append(f"Profit {p:+.1f}% on the same time last year" if p is not None else "Profit growth not measurable: loss last year")
    checks = [1 if s >= L["sales_growth_good"] else 0, 1 if p is not None and p >= L["profit_growth_good"] else 0]
    if s < 0 and p is not None and p < 0:
        checks.append(-1)
    if any(v <= 0 for v in f["q_profit"].values()):
        why.append("A loss in one of the recent quarters")
        checks.append(0)
    op = versus_last_year(f["q_op"], f["y_op"])
    if not f["financial"] and op and sales[0] > 0:
        m = 100 * (op[0] / sales[0] - op[1] / sales[1])
        why.append(f"Pre-tax profit margin {m:+.1f} points in a year")
        checks.append(0 if m < -L["margin_fall_max"] else 1)
        if op[0] < op[1] and profit[0] > profit[1]:
            why.append("Net profit rose but profit before tax fell, so the rise came from tax or one-time items")
            checks.append(0)
    if (g := growth(f["y_sales"], 36)) is not None:
        why.append(f"3-year sales growth {100 * ((1 + g / 100) ** (1 / 3) - 1):+.1f}% a year")
    return grade(checks), why


def balance_sheet_analyst(f, L):
    if f["financial"] is None:
        return "no data", ["Sector not available, so the right rules (company or bank) cannot be chosen"]
    if f["financial"]:
        got = [band(f["roe"], L["bank_roe_good"], L["bank_roe_weak"], "ROE {}"), band(f["roa"], L["bank_roa_good"], L["bank_roa_weak"], "ROA {}")]
        if f["npa"] is not None:
            got.append(band(f["npa"], L["bank_npa_good"], L["bank_npa_weak"], "Bad loans (net NPA) {}%", False))
        return grade([g[0] for g in got]), ["Bank/finance rules used (liabilities and ROCE not judged)" + (". Bad loans not available" if f["npa"] is None else "")] + [g[1] for g in got]
    years = sorted(set(f["y_cash"]) & set(f["y_profit"]))[-3:]
    profit = sum(f["y_profit"][y] for y in years)
    conv = sum(f["y_cash"][y] for y in years) / profit if len(years) == 3 and profit > 0 else None
    last = max(f["assets"].keys() & f["liabilities"].keys(), default=None)
    equity = f["assets"][last] - f["liabilities"][last] if last else None
    if equity is not None and equity <= 0:
        return "weak", ["Liabilities are more than assets"]
    got = [band(f["roce"], L["roce_good"], L["roce_weak"], "ROCE {}"),
           band(f["liabilities"][last] / equity if last else None, L["liabilities_equity_good"], L["liabilities_equity_weak"], "All liabilities to equity {} (Upstox gives no separate debt figure)", False),
           band(conv, L["cash_conversion_good"], L["cash_conversion_weak"], "Cash earned per rupee of profit, 3 years: {}")]
    before = back(last, 12) if last else None
    if before in f["assets"] and before in f["liabilities"] and (old := f["assets"][before] - f["liabilities"][before]) > 0:
        rise = f["liabilities"][last] / equity - f["liabilities"][before] / old
        if rise > L["liabilities_equity_rise_max"]:
            got.append((0, f"Liabilities to equity went up by {rise:.1f} in a year"))
    return grade([g[0] for g in got]), [g[1] for g in got]


def ownership_analyst(f, L):
    pl = f["pledge"]
    why = [f"Pledged: {pl:.1f}% of promoter holding" if pl is not None else "Pledge not checked"]
    if pl is not None and pl > L["pledge_block"]:
        return "weak", why

    def move(s):  # oldest to newest quarter that Upstox sends, normally four quarters
        return s[max(s)] - s[min(s)] if len(s) > 1 else None
    pro, fii, dii = move(f["promoter"]), move(f["fii"]), move(f["dii"])
    why += [f"{n} {v:+.1f} points over the quarters available" for n, v in (("Promoters", pro), ("FII", fii), ("DII", dii)) if v is not None]
    if pro is None and fii is None and dii is None:
        return "no data", why + ["Shareholding history not available"]
    if pro is not None and pro <= -L["promoter_fall_weak"]:
        return "weak", why
    steady = pro is None or pro >= -0.5  # None: companies without promoters are not punished
    known = fii is not None and dii is not None
    return ("good" if steady and known and fii + dii >= L["institution_rise_good"] else "mixed"), why


def peg_ratio(pe, y_profit):
    """(PEG, profit growth % a year over 3 years). PEG has no meaning for a loss or when profit has not grown."""
    g3 = growth(y_profit, 36)
    g = 100 * ((1 + g3 / 100) ** (1 / 3) - 1) if g3 is not None and g3 > -100 else None
    return (pe / g if pe and pe > 0 and g and g > 0 else None), g


def new_equity(f):
    """Biggest yearly rise in equity that profit does not explain, in % of the equity before: new shares or a merger."""
    eq = {y: f["assets"][y] - f["liabilities"][y] for y in f["assets"].keys() & f["liabilities"].keys()}
    got = [100 * (eq[y] - eq[p] - f["y_profit"][y]) / eq[p] for y in eq if (p := back(y, 12)) in eq and eq[p] > 0 and y in f["y_profit"]]
    return max(got, default=0)


def valuation_analyst(f, L):
    """PEG leads. The low/base/high range versus today's price can only hold a good PEG back. Not a price target."""
    pe, spe = f["pe"], f["sector_pe"]
    peg, g3 = peg_ratio(pe, f["y_profit"])
    if not pe or pe <= 0 or g3 is None:
        return "no data", ["PE or 3-year profit growth not available (or a loss)"], None
    if peg is None:
        check, text = -1, f"PEG not possible: profit changed {g3:+.1f}% a year over 3 years"
    else:
        check, text = band(peg, L["peg_good"], L["peg_weak"], "PEG {}", False)
        text = f"PEG {peg:.2f} = PE {pe:.1f} / profit growth {g3:.1f}% a year over 3 years"
        if g3 > L["peg_growth_doubt"]:
            check, text = min(check, 0), text + ". Growth this high rarely lasts, so PEG looks cheaper than it is"
        if (n := new_equity(f)) > L["peg_new_equity_max"]:
            check, text = min(check, 0), text + f". Equity rose {n:.0f}% in a year beyond profit (new shares or a merger), so part of this growth was bought and PEG looks cheaper than it is"
    if not spe or spe <= 0:
        return grade([check]), [text, f"PE {pe:.1f}. No low/base/high range: it needs the sector's PE from: python run.py emerging"], None
    n, need = L["valuation_years"], 1 + L["valuation_required_return"] / 100
    g = min(g3, L["valuation_growth_cap"])
    cases = {"low": (g - abs(g) / 2, 0.8 * min(pe, spe)), "base": (g, min(pe, spe)), "high": (g, max(pe, spe))}
    out = {k: round(100 * ((1 + a / 100) ** n * b / pe / need ** n - 1)) for k, (a, b) in cases.items()}
    why = [text, f"PE {pe:.1f}, middle company of the sector {spe:.1f}"] + [f"{k}: {out[k]:+d}% vs today, if profit grows {a:.0f}% a year for {n} years and PE ends at {b:.0f}" for k, (a, b) in cases.items()]
    return grade([check, 0 if out["high"] < 0 else 1]), why, out


def group_value(vals, L):
    """vals: (pe, peg) of a group's companies. The middle one, so a single costly share does not decide it. Losses have no PE."""
    out = {}
    for name, got in (("pe", [v[0] for v in vals if v[0] and v[0] > 0]), ("peg", [v[1] for v in vals if v[1] is not None])):
        out |= {name: round(median(got), 2) if len(got) >= L["group_min_companies"] else None, name + "_from": len(got)}
    return out


def fundamental_head(f, votes, L, today=None):
    """Strong / Okay / Weak / No data. Results and balance sheet are compulsory evidence."""
    v = {k: x[0] for k, x in votes.items()}
    if "no data" in (v["results"], v["balance"]):
        return "No data", ["Results or balance sheet evidence is missing"]
    y, m = max(f["q_profit"])
    age = ((today or date.today()) - date(y, m, monthrange(y, m)[1])).days
    if age > L["results_max_age_days"]:
        return "No data", [f"Latest results are {age} days old"]
    if f["pledge"] is not None and f["pledge"] > L["pledge_block"]:
        return "Weak", [f"Pledge above {L['pledge_block']}%"]
    weak = [k for k in v if v[k] == "weak"]
    if len(weak) >= 2:
        return "Weak", ["Weak on: " + ", ".join(weak)]
    if v["results"] == v["balance"] == "good" and not weak:
        return "Strong", ["Results and balance sheet both good, nothing weak"]
    return "Okay", [("Weak on: " + weak[0]) if weak else "Not good enough on both results and balance sheet"]


def stock_finder(f, L):
    """Second cut over all of NSE. Returns None when the stock should go to the full team, else why not."""
    if f["market_cap_cr"] is None:
        return "no profit or missing quarters"
    if f["market_cap_cr"] < L["min_market_cap_cr"]:
        return "small company"
    s, p = pct(versus_last_year(f["q_sales"], f["y_sales"])), pct(versus_last_year(f["q_profit"], f["y_profit"]))
    if s is None or p is None:
        return "last year not available or a loss"
    if s < L["sales_growth_good"] or p < L["profit_growth_good"]:
        return "growth too low"
    return None


def low_returns(f, L):
    """Checked first because it needs one call. ROCE does not suit banks, ROE does."""
    if f["roce"] is None and f["roe"] is None:
        return "no data"
    return "returns too low" if (f["roce"] or 0) < L["roce_good"] and (f["roe"] or 0) < L["bank_roe_good"] else None


def theme_scout(text, themes):
    """{theme: the words around the match}. A mention is not proof that the theme is a big part of sales."""
    out = {}
    for theme, words in themes.items():
        m = re.search(r"\b(?:" + "|".join(r"[\W_]+".join(map(re.escape, w.split())) for w in words) + r")s?\b", text or "", re.I)
        if m:
            before, after = text[:m.start()], text[m.end():]
            out[theme] = " ".join((re.search(r"(\S+\s+){0,6}\S*$", before)[0] + m[0] + re.match(r"\S*(\s+\S+){0,6}", after)[0]).split())
    return out


def sales_speed(f, L):
    """(growth now, growth in the last full year) in percent; None for tiny companies, whose percentages mislead."""
    if (ttm(f["q_sales"]) or 0) < L["player_min_sales_cr"]:
        return None
    now = pct(versus_last_year(f["q_sales"], f["y_sales"]))
    return None if now is None else (now, growth(f["y_sales"], 12))


def sector_demand_analyst(speeds, L):
    """Reads demand from the sales of a theme's or sector's companies. It measures what has happened, it does not predict."""
    n = len(speeds)
    if n < L["group_min_companies"]:
        return dict(stage="Too few", measured=n)
    now, before = median(s[0] for s in speeds), [s[1] for s in speeds if s[1] is not None]
    before = median(before) if before else None
    breadth = 100 * sum(s[0] >= L["group_growth_good"] for s in speeds) / n
    faster = before is not None and now - before >= L["group_speed_up"]
    pioneers = sum(s[0] >= L["player_growth_good"] and s[1] is not None and s[0] - s[1] >= L["group_speed_up"] for s in speeds)
    broad = now >= L["group_growth_good"] and breadth >= L["group_breadth_good"]
    stage = "Emerging" if broad and faster else "Growing" if broad else "Early" if pioneers >= 2 else "Slow"
    return dict(stage=stage, measured=n, growth=round(now, 1), before=None if before is None else round(before, 1), breadth=round(breadth))


def emerging_player_finder(speed, groups, L):
    """groups: the results of the company's own theme and sector. Must beat a live group's middle company and its own past."""
    live = [g["growth"] for g in groups if g["stage"] in ("Emerging", "Growing", "Early")]
    return bool(live and speed[1] is not None and speed[0] >= L["player_growth_good"] and speed[0] - speed[1] >= L["group_speed_up"] and round(speed[0], 1) > min(live))


ROUNDUP = re.compile(r"nifty|sensex|stocks to watch|market wrap|top (gainers|losers)|52-week|all-time high|stock market|worst-performing|best-performing", re.I)
NEWS_KINDS = [(kind, re.compile(rf"\b({words})\b", re.I)) for kind, words in (
    ("risk", r"frauds?|scam|cyber\w*|resign\w*|steps? down|quits?|auditor|probe|raids?|arrest\w*|penalt\w+|fined|show[- ]cause|(tax|gst) (demand|notice)|downgrad\w+|default\w*|insolvency|bankruptcy|pledg\w+|recalls?|bans?|banned"),
    ("watch", r"results?|q[1-4]|board meeting|stake|block deal|bonus|stock split|buyback|qip|rights issue|merger|demerger|acqui\w+|invests?|dividend"),
    ("good", r"(bags?|wins?|secures?|receives?|gets?) .*(orders?|contracts?|projects?)|approval|upgrad\w+|commission\w*|new plant|capacity"))]


def news_watcher(symbol, name, articles):
    """Labels headlines by fixed words. It never changes a verdict. Market round-ups are left out."""
    words = [w for w in re.findall(r"[\w&'-]+", name.upper()) if w not in ("THE", "LTD", "LIMITED", "CO", "COMPANY", "CORP", "CORPORATION")]
    short = words[:3 if words[1:2] == ["OF"] else 2]
    if len(short) == 2 and short[1] in ("INDIA", "INDUSTRIES"):  # headlines drop these
        short = short[:1]
    about = re.compile(rf"(?<!\w)({re.escape(symbol)}|(?i:{re.escape(' '.join(short))}))(?!\w)") if short else re.compile(rf"\b{re.escape(symbol)}\b")
    out, seen = [], set()
    for a in sorted(articles, key=lambda a: -(a.get("published_time") or 0)):
        title, link = " ".join((a.get("heading") or "").split()), a.get("article_link") or ""
        if not title or title in seen or ROUNDUP.search(title) or not link.startswith("https://"):
            continue
        seen.add(title)
        # a headline that does not name this company may be about another one, so it gets no label
        kind = next((k for k, words in NEWS_KINDS if words.search(title)), "info") if about.search(title) else "info"
        out.append(dict(kind=kind, title=title, link=link, at=a.get("published_time")))
    return out


def judge(symbol, f, L, today=None):
    votes = {"results": results_analyst(f, L), "balance": balance_sheet_analyst(f, L), "ownership": ownership_analyst(f, L)}
    *val, scenario = valuation_analyst(f, L)
    votes["valuation"] = tuple(val)
    verdict, why = fundamental_head(f, votes, L, today)
    peg, g3 = peg_ratio(f["pe"], f["y_profit"])
    return dict(symbol=symbol, verdict=verdict, why=why, sector=f["sector"], accounts=f["kind"], market_cap_cr=f["market_cap_cr"] and round(f["market_cap_cr"]),
                results_of="%d-%02d" % max(f["q_profit"]) if f["q_profit"] else None, scenario=scenario,
                pe=f["pe"], sector_pe=f["sector_pe"], peg=peg and round(peg, 2), profit_growth=None if g3 is None else round(g3, 1),
                profit=[[f"FY{y % 100:02d}", round(v)] for (y, _), v in sorted(f["y_profit"].items())],
                votes={k: dict(verdict=a, why=b) for k, (a, b) in votes.items()})
