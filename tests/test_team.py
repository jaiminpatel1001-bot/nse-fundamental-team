"""Made-up companies only. Run: python -m unittest discover -s tests"""
import copy, io, json, os, sys, tempfile, unittest, urllib.error
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway, run, source as S
from agents import group_value, judge, low_returns, news_watcher, peg_ratio, sector_demand_analyst, stock_finder, theme_scout

L = json.loads((S.ROOT / "limits.json").read_text())
TODAY = date(2026, 12, 27)
Q = ["Sep 2026", "Jun 2026", "Mar 2026", "Dec 2025"]  # Upstox documents four periods
Y = ["Mar 2026", "Mar 2025", "Mar 2024", "Mar 2023"]


def row(name, periods, vals, key="category"):
    return {key: name, "history": [{"period": p, "value": v} for p, v in zip(periods, vals)]}


GOOD = {
    "income-statement?type=consolidated&time_period=quarterly": {"income_statement": [
        row("revenue", Q, [1300, 1200, 1150, 1100]), row("operating_profit", Q, [260, 230, 220, 210]), row("net_profit", Q, [130, 120, 110, 105])]},
    "income-statement?type=consolidated&time_period=yearly": {"income_statement": [row("revenue", Y, [4200, 3600, 3000, 2600]), row("operating_profit", Y, [790, 650, 540, 450]), row("net_profit", Y, [420, 350, 290, 240])]},
    "cash-flow?type=consolidated": {"cash_flow": [row("operating", Y, [400, 340, 280, 230])]},
    "key-ratios": [dict(name="P/E", company_value="30", sector_value="32"), dict(name="ROCE", company_value="22%", sector_value=15),
                   dict(name="ROE", company_value=18, sector_value=12)],
    "balance-sheet?type=consolidated": {"history": [dict(period="Mar 2026", total_asset=1600, total_liability=600), dict(period="Mar 2025", total_asset=1400, total_liability=900)]},
    "share-holdings": [row("promoters", Q, [55, 55, 55, 55]), row("fii", Q, [14, 13, 13, 12]), row("other_dii", Q, [6, 6, 5, 5]), row("mutual_funds", Q, [5, 5, 5, 5])],
    "profile": {"sector": "Capital Goods"},
}


class Fake:
    def __init__(self, data): self.d = data
    def fetch(self, isin, name, **p): return self.d.get(name + ("?" + "&".join(f"{k}={v}" for k, v in p.items()) if p else ""))


def verdict(change=None, pledge=None, today=TODAY):
    d = copy.deepcopy(GOOD)
    if change: change(d)
    return judge("DEMO", S.full_facts(Fake(d), "INE0", pledge, {"Capital Goods": 32}), L, today)


def ratio(name, v):
    def f(d): next(r for r in d["key-ratios"] if r["name"] == name)["company_value"] = v
    return f


def liabilities(v):
    def f(d): d["balance-sheet?type=consolidated"]["history"][0]["total_liability"] = v
    return f


class Team(unittest.TestCase):
    def test_periods(self):
        for t, want in {"Mar 2026": (2026, 3), "Mar'26": (2026, 3), "31-03-2026": (2026, 3), "2026-03-31": (2026, 3), "FY26": (2026, 3), "Q2 FY27": (2026, 9),
                        "Q3FY2027": (2026, 12), "31 March 2026": (2026, 3), "TTM": None, "2026-13": None, None: None}.items():
            self.assertEqual(S.period(t), want, t)

    def test_good_company_is_strong_and_history_order_does_not_matter(self):
        self.assertEqual(verdict()["verdict"], "Strong")
        def flip(d):
            for r in d["income-statement?type=consolidated&time_period=quarterly"]["income_statement"]: r["history"].reverse()
        self.assertEqual(verdict(flip), verdict())

    def test_blocks(self):
        self.assertEqual(verdict(pledge=35)["verdict"], "Weak")
        self.assertEqual(verdict(today=date(2027, 6, 1))["verdict"], "No data")
        self.assertEqual(verdict(liabilities(1200))["verdict"], "Okay")
        self.assertEqual(verdict(ratio("ROCE", None))["verdict"], "Okay")  # missing evidence never gives Strong
        self.assertEqual(verdict(lambda d: d.pop("profile"))["verdict"], "No data")
        self.assertEqual(verdict(lambda d: d.clear())["verdict"], "No data")

    def test_loss_and_two_weak(self):
        def loss(d):
            d["income-statement?type=consolidated&time_period=quarterly"]["income_statement"][2]["history"][0]["value"] = -5
            ratio("ROCE", 3)(d)
        self.assertEqual(verdict(loss)["verdict"], "Weak")

    def test_traps_are_never_good(self):
        def quarter(line, i, v):
            def f(d): d["income-statement?type=consolidated&time_period=quarterly"]["income_statement"][line]["history"][i]["value"] = v
            return f
        def vote(change, agent):
            v = verdict(change)["votes"][agent]
            return v["verdict"], " ".join(v["why"])
        got, why = vote(quarter(2, 3, -1), "results")
        self.assertEqual(got, "mixed"); self.assertIn("A loss in one", why)
        def one_time(d): quarter(1, 0, 130)(d); quarter(1, 1, 130)(d)  # operating profit 260 against 360 last year
        got, why = vote(one_time, "results")
        self.assertEqual(got, "mixed"); self.assertIn("one-time items", why)
        def borrowed(d):
            h = d["balance-sheet?type=consolidated"]["history"]; h[0]["total_liability"] = 790; h[1]["total_liability"] = 300
        got, why = vote(borrowed, "balance")  # 0.98 is within the limit, but it was 0.27
        self.assertEqual(got, "mixed"); self.assertIn("went up by 0.7", why)

    def test_bank_rules_ignore_debt(self):
        def bank(d):
            d["profile"]["sector"] = "Private Banks"
            liabilities(1500)(d)
            d["key-ratios"].append(dict(name="ROA", company_value=1.4, sector_value=1))
        self.assertEqual(verdict(bank)["votes"]["balance"]["verdict"], "good")
        def bad_loans(d): bank(d); d["key-ratios"].append(dict(name="Net NPA", company_value="4.1%", sector_value="1%"))
        self.assertEqual(verdict(bad_loans)["votes"]["balance"]["verdict"], "weak")

    def test_valuation_math(self):
        s = verdict()["scenario"]
        g = (420 / 240) ** (1 / 3)
        self.assertEqual(s["base"], round(100 * (g ** 3 / 1.12 ** 3 - 1)))
        self.assertTrue(s["low"] < s["base"] < s["high"])

    def test_peg(self):
        r = verdict()
        self.assertEqual((r["peg"], r["profit_growth"]), (1.46, 20.5))  # 30 / 20.5
        self.assertEqual(r["votes"]["valuation"]["verdict"], "mixed")
        self.assertEqual(verdict(ratio("P/E", 18))["votes"]["valuation"]["verdict"], "good")
        self.assertEqual(verdict(ratio("P/E", 60))["votes"]["valuation"]["verdict"], "weak")
        def profit(first):
            def f(d): d["income-statement?type=consolidated&time_period=yearly"]["income_statement"][2]["history"][3]["value"] = first
            return f
        self.assertEqual(verdict(profit(100))["votes"]["valuation"]["verdict"], "mixed")  # PEG 0.5, but 61% a year is doubted
        def merger(d): ratio("P/E", 18)(d); d["balance-sheet?type=consolidated"]["history"][1].update(total_asset=700, total_liability=300)
        v = verdict(merger)["votes"]["valuation"]  # equity 400 to 1000 with a profit of 420
        self.assertEqual(v["verdict"], "mixed"); self.assertIn("45%", v["why"][0])
        alone = judge("DEMO", S.full_facts(Fake(GOOD), "INE0"), L, TODAY)  # Upstox's own sector PE must not be used
        self.assertEqual((alone["sector_pe"], alone["scenario"]), (None, None))
        shrunk = verdict(profit(500))
        self.assertEqual((shrunk["peg"], shrunk["votes"]["valuation"]["verdict"]), (None, "weak"))
        self.assertEqual(verdict(profit(-5))["votes"]["valuation"]["verdict"], "no data")
        self.assertEqual(peg_ratio(None, {}), (None, None))
        self.assertEqual(group_value([(10, 1), (20, 2), (90, 9), (-5, None)], L), dict(pe=20, pe_from=3, peg=2, peg_from=3))
        self.assertIsNone(group_value([(10, 1), (20, None)], L)["peg"])

    def test_ttm_needs_all_quarters(self):
        # Apr-Sep 2025 = 4200 - 1150 - 1100 = 1950, worked out without last year's quarters
        q, y = {(2026, 9): 1300, (2026, 6): 1200, (2026, 3): 1150, (2025, 12): 1100}, {(2026, 3): 4200, (2025, 3): 3600}
        self.assertEqual(S.versus_last_year(q, y)[:2], (2500, 1950))
        self.assertEqual(S.versus_last_year({**q, (2025, 9): 1000}, y)[:2], (1300, 1000))
        self.assertEqual(S.versus_last_year({(2026, 3): 1}, y)[:2], (4200, 3600))
        # year ends in December: Jan-Sep 2026 = 3650, Jan-Sep 2025 = 4200 - 1100
        self.assertEqual(S.versus_last_year(q, {(2025, 12): 4200, (2024, 12): 3600}), (3650, 3100, "9 months since Dec"))
        self.assertIsNone(S.versus_last_year(q, {(2025, 3): 3600}))
        self.assertIsNone(S.ttm({(2026, 9): 1, (2026, 6): 1, (2025, 12): 1, (2025, 9): 1}))

    def test_finder(self):
        f = S.full_facts(Fake(GOOD), "INE0")
        self.assertEqual(f["market_cap_cr"], 30 * 465)
        self.assertIsNone(stock_finder(f, L))
        self.assertEqual(stock_finder(dict(f, market_cap_cr=500), L), "small company")
        self.assertEqual(low_returns(dict(f, roce=5, roe=5), L), "returns too low")

    def test_years_labelled_as_quarters_are_dropped(self):
        def broken(d): d["income-statement?type=consolidated&time_period=quarterly"]["income_statement"] = [row(n, Q, v) for n, v in (("revenue", [4200, 3600, 3000, 2600]), ("net_profit", [420, 350, 290, 240]))]
        self.assertEqual(verdict(broken)["verdict"], "No data")

    def test_standalone_fallback(self):
        d = {k.replace("consolidated", "standalone"): v for k, v in GOOD.items()}
        self.assertEqual(judge("DEMO", S.full_facts(Fake(d), "INE0"), L, TODAY)["accounts"], "standalone")

    def test_finder_run_and_page(self):
        rows, funnel = run.find(Fake(GOOD), {"DEMO": ("INE0", "<b>Demo</b>")}, L, {})
        self.assertEqual(funnel, {"sent to the team": 1})
        html = run.page(dict(made_at="x", mode="find", source="y", funnel=funnel, stocks=rows))
        self.assertNotIn("<b>Demo", html)
        self.assertNotIn("/*DATA*/null", html)
        self.assertEqual(rows[0]["profit"][-1], ["FY26", 420])
        with self.assertRaises(S.Stop):
            run.find(Fake({}), {f"D{i}": ("INE0", "") for i in range(30)}, L, {})

    def test_scan_a_list(self):
        from types import SimpleNamespace as N
        uni = {x: (x, x) for x in "ABC"}
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "nifty500.txt"; f.write_text("NSE:C, a\nZZZ A")
            self.assertEqual(run.scope(uni, N(file=f, limit=None)), ({"A": ("A", "A"), "C": ("C", "C")}, "nifty500, 2 stocks"))
        self.assertEqual(run.scope(uni, N(file=None, limit=1))[0], {"A": ("A", "A")})

    def test_theme_words(self):
        T = json.loads((S.ROOT / "themes.json").read_text())
        for text, want in {"Makes valves for nuclear power plants.": ["Nuclear"], "Precision aerospace and defence parts": ["Aerospace and defence"],
                           "Lithium-ion cells; printed circuit boards": ["Electronics manufacturing", "Battery and energy storage"],
                           "Chocolate wafers, potato chips and a satellite television channel": [], None: []}.items():
            self.assertEqual(list(theme_scout(text, T)), want, text)
        self.assertEqual(theme_scout("One two three four five six seven non-nuclear work", T), {"Nuclear": "two three four five six seven non-nuclear work"})

    def test_sector_stages(self):
        def stage(*s): return sector_demand_analyst(list(s), L)["stage"]
        self.assertEqual(stage((40, 10), (30, 12), (20, 9)), "Emerging")
        self.assertEqual(stage((20, 25), (18, 22), (17, 20)), "Growing")
        self.assertEqual(stage((60, 10), (50, 5), (2, 3), (1, 2), (0, 4)), "Early")
        self.assertEqual(stage((3, 5), (2, 4), (1, 9)), "Slow")
        self.assertEqual(stage((90, 1)), "Too few")

    def test_emerging_run(self):
        class Many(Fake):  # A, B fast and speeding up, C slow, D fast but giant
            def fetch(self, isin, name, **p):
                d = copy.deepcopy(super().fetch(isin, name, **p))
                if name == "profile": return dict(sector="Industrial Products", company_profile="Supplies nuclear equipment")
                if name == "income-statement" and p["time_period"] == "quarterly" and isin != "C":
                    for r in d["income_statement"]:
                        for h in r["history"][:2]: h["value"] *= 1.4 if isin == "A" else 1.2
                if name == "key-ratios" and isin == "D": d[0]["company_value"] = 90
                return d
        rows, groups = run.emerging(Many(GOOD), {x: (x, x) for x in "ABCD"}, L, {}, {"Nuclear": ["nuclear"], "Semiconductor": ["semiconductor"]})
        self.assertEqual([r["symbol"] for r in rows], ["A"])  # B and D only equal the middle company or are too big
        self.assertEqual(rows[0]["emerging"]["groups"], ["Nuclear", "Industrial Products"])
        self.assertEqual([(g["name"], g["stage"]) for g in groups], [("Nuclear", "Emerging"), ("Semiconductor", "Too few"), ("Industrial Products", "Emerging")])
        self.assertEqual(rows[0]["sector_pe"], 30)
        self.assertEqual((groups[0]["pe"], groups[0]["peg"], groups[0]["peg_from"]), (30, 1.46, 4))
        self.assertIn("Emerging", run.page(dict(made_at="x", mode="emerging", source="y", funnel=None, groups=groups, stocks=rows)))

    def test_loss_company_size_from_book_value(self):
        d = copy.deepcopy(GOOD); d["key-ratios"][0]["company_value"] = "-"; d["key-ratios"].append(dict(name="P/B", company_value="4", sector_value="3"))
        self.assertEqual(S.full_facts(Fake(d), "INE0")["market_cap_cr"], 4000)

    def test_universe_keeps_only_company_shares(self):
        base = dict(segment="NSE_EQ", instrument_type="EQ", name="n")
        rows = [dict(base, trading_symbol="A", isin="INE1"), dict(base, trading_symbol="ETF", isin="INF1"), dict(base, trading_symbol="F", isin="INE2", segment="NSE_FO")]
        self.assertEqual(list(S.pick_companies(rows)), ["A"])


class Gateway(unittest.TestCase):
    def test_gateway(self):
        now = datetime.fromisoformat("2026-12-27T20:00+05:30")
        def stock(v): return dict(symbol="DEMO", isin="INE0", verdict=v, why=["w"], votes={})
        with tempfile.TemporaryDirectory() as t:
            def write(name, day, v): (Path(t) / name).write_text(json.dumps(dict(made_at=f"2026-12-{day}T19:00+05:30", stocks=[stock(v)])))
            def vote(s): return gateway.fund_vote(s, out=t, now=now)["verdict"]
            self.assertEqual(vote("DEMO"), "No data")  # nothing judged yet
            write("find.json", 26, "Strong"); write("check.json", 27, "Weak")
            for key in ("DEMO", "nse:demo", "INE0", "NSE_EQ|INE0"):
                self.assertEqual(vote(key), "Weak")  # the newer file wins
            self.assertEqual(vote("OTHER"), "No data")
            (Path(t) / "check.json").write_text("{broken")
            self.assertEqual(vote("DEMO"), "Strong")
            write("find.json", 10, "Strong")
            self.assertEqual(vote("DEMO"), "No data")  # too old


class Client(unittest.TestCase):
    def api(self, answers):
        self.calls = []
        def get(url, headers):
            self.calls.append(url); a = answers.pop(0)
            if isinstance(a, int): raise urllib.error.HTTPError(url, a, "x", {}, io.BytesIO())
            return json.dumps(a).encode()
        return S.Upstox(L, ":memory:", get, lambda s: None)

    def setUp(self):
        p = mock.patch.dict(os.environ, UPSTOX_ANALYTICS_TOKEN="not-real"); p.start(); self.addCleanup(p.stop)

    def test_news(self):
        def art(t, link="https://x.example/a"): return dict(heading=t, article_link=link, published_time=1)
        kinds = lambda sym, name, *t: [n["kind"] for n in news_watcher(sym, name, [art(x) for x in t])]
        self.assertEqual(kinds("ABK", "BANK OF ALPHA", "Bank of Alpha cyber fraud: money returned", "Bank of Beta fraud found", "Stocks to watch: Bank of Alpha fraud"), ["risk", "info"])
        self.assertEqual(kinds("DEMO", "DEMO INDIA LIMITED", "Demo bags order worth 5 crore", "Demo shares jump", "Demo to consider bonus issue"), ["good", "info", "watch"])
        self.assertEqual(news_watcher("DEMO", "DEMO LTD", [art("Demo fraud", "javascript:alert(1)")]), [])
        page = lambda n: dict(status="success", data={"NSE_EQ|INE0": [art(str(i)) for i in range(n)]})
        self.assertEqual(len(S.news(self.api([page(100), page(3)]), ["INE0"])["INE0"]), 103)
        rows = [dict(symbol="DEMO", name="Demo", isin="INE0", verdict="Strong")]
        self.assertEqual(run.add_news(self.api([403]), rows), rows)

    def test_retry_then_cache(self):
        a = self.api([429, {"status": "success", "data": [1]}])
        self.assertEqual([a.fetch("I", "key-ratios"), a.fetch("I", "key-ratios")], [[1], [1]])
        self.assertEqual(len(self.calls), 2)

    def test_bad_token_stops_and_missing_stock_does_not(self):
        with self.assertRaises(S.Stop) as e: self.api([401]).fetch("I", "x")
        self.assertNotIn("not-real", str(e.exception))
        self.assertIsNone(self.api([404]).fetch("I", "x"))

    def test_outage_is_not_cached(self):
        a = self.api([500] * 4 + [{"status": "success", "data": [2]}])
        with self.assertRaises(S.Stop): a.fetch("I", "x")
        self.assertEqual(a.fetch("I", "x"), [2])


if __name__ == "__main__":
    unittest.main()
