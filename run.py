"""python run.py probe RELIANCE | check TCS INFY | check --file picks.txt | find | emerging  (both take --file nifty500.txt or --limit 50)"""
import argparse, json, sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import source
from agents import emerging_player_finder, group_value, judge, low_returns, news_watcher, peg_ratio, sales_speed, sector_demand_analyst, stock_finder, theme_scout
from source import ROOT, Stop

ORDER = ["Strong", "Okay", "Weak", "No data"]


def saved_sector_pe(max_age_days=30):
    """{sector: PE of its middle company} from the last full emerging run; empty when there is none or it is old."""
    try:
        d = json.loads((ROOT / "out" / "emerging.json").read_text(encoding="utf-8"))
        if d["trial"] or (datetime.now().astimezone() - datetime.fromisoformat(d["made_at"])).days > max_age_days:
            return {}
        return {g["name"]: g["pe"] for g in d["groups"] if g["kind"] == "sector"}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def check(api, uni, symbols, L, pledge, sector_pe=None):
    out = []
    for s in symbols:
        if s not in uni:
            out.append(dict(symbol=s, name="", verdict="No data", why=["Not found in the NSE stock list"], votes={}, scenario=None))
            continue
        isin, name = uni[s]
        out.append(dict(judge(s, source.full_facts(api, isin, pledge.get(s), sector_pe), L), isin=isin, name=name))
        print(f"{s}: {out[-1]['verdict']}", flush=True)
    return out


def find(api, uni, L, pledge, sector_pe=None):
    left, short = Counter(), []
    for i, (s, (isin, _)) in enumerate(sorted(uni.items()), 1):
        f = source.ratios(api, isin)
        why = low_returns(f, L)
        if not why:
            f.update(source.income(api, isin))
            f["market_cap_cr"] = source.market_cap(f)
            why = stock_finder(f, L)
        left[why or "sent to the team"] += 1
        if not why:
            short.append(s)
        if i == 25 and not left.keys() - {"no data"}:
            raise Stop("The first 25 stocks gave no usable data. Run: python run.py probe RELIANCE")
        if i % 50 == 0:
            print(f"{i} of {len(uni)} scanned, {len(short)} shortlisted", flush=True)
    return check(api, uni, short, L, pledge, sector_pe), dict(left)


def emerging(api, uni, L, pledge, themes):
    """Themes and sectors whose sales are speeding up, and the smaller fast companies inside them."""
    groups, seen, value = {}, {}, {}
    for i, (s, (isin, _)) in enumerate(sorted(uni.items()), 1):
        p = source.profile(api, isin)
        tags = theme_scout(p.get("company_profile"), themes)
        accounts = source.income(api, isin)
        speed = sales_speed(accounts, L)
        if i == 25 and not seen and not groups:
            raise Stop("The first 25 stocks gave no usable data. Run: python run.py probe RELIANCE")
        for kind, name in [("theme", t) for t in tags] + ([("sector", p["sector"])] if p.get("sector") else []):
            groups.setdefault((kind, name), {})[s] = speed
        if speed:
            seen[s] = (speed, tags, p.get("sector"))
            pe = source.ratios(api, isin)["pe"]
            value[s] = pe, peg_ratio(pe, accounts["y_profit"])[0]
        if i % 50 == 0:
            print(f"{i} of {len(uni)} read", flush=True)
    heat = {k: sector_demand_analyst([v for v in m.values() if v], L) for k, m in groups.items()}
    picked = {}
    for s, (speed, tags, sector) in seen.items():
        mine = [("theme", t) for t in tags] + ([("sector", sector)] if sector else [])
        if emerging_player_finder(speed, [heat[k] for k in mine], L):
            picked[s] = dict(groups=[k[1] for k in mine], growth=round(speed[0], 1), before=round(speed[1], 1), found=tags)
    order = ["Emerging", "Growing", "Early", "Slow", "Too few"]
    out = [dict(kind=k, name=n, companies=len(groups[k, n]), **h, **group_value([value[s] for s in groups[k, n] if s in value], L)) for (k, n), h in heat.items()]
    out += [dict(kind="theme", name=t, companies=0, stage="Too few", measured=0) for t in themes if ("theme", t) not in heat]
    out.sort(key=lambda g: (g["kind"] != "theme", order.index(g["stage"]), -g.get("growth", 0)))
    sector_pe = {g["name"]: g["pe"] for g in out if g["kind"] == "sector"}
    rows = [dict(r, emerging=picked[r["symbol"]]) for r in check(api, uni, list(picked), L, pledge, sector_pe)
            if L["min_market_cap_cr"] <= (r["market_cap_cr"] or 0) <= L["player_max_market_cap_cr"]]
    return rows, out


def add_news(api, rows):
    """News is an extra: when it fails, the finished verdicts are still saved and the page says it is missing."""
    try:
        got = source.news(api, [r["isin"] for r in rows if r.get("isin")])
    except Stop as e:
        print(f"News left out: {e}")
        return rows
    return [dict(r, news=news_watcher(r["symbol"], r["name"], got.get(r["isin"], []))) if r.get("isin") else r for r in rows]


def save(rows, mode, L, funnel=None, groups=None, trial=False, label=None):
    rows.sort(key=lambda r: (ORDER.index(r["verdict"]), -sum(v["verdict"] == "good" for v in r["votes"].values()), r["symbol"]))
    now = datetime.now().astimezone().isoformat(timespec="minutes")
    (ROOT / "out").mkdir(exist_ok=True)
    data = dict(made_at=now, mode=mode, trial=trial, scope=label, source="Upstox Fundamentals API", peg_limits=[L["peg_good"], L["peg_weak"]], funnel=funnel, groups=groups, stocks=rows)
    target, tmp = ROOT / "out" / f"{mode}.json", ROOT / "out" / f"{mode}.tmp"
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)  # another program reading it never sees a half-written file
    (ROOT / "out" / f"{mode}.html").write_text(page(data), encoding="utf-8")
    print(f"\n{dict(Counter(r['verdict'] for r in rows))}\nReport: {ROOT / 'out' / (mode + '.html')}")


def page(d):
    """page.html with the data put in; '<' is escaped so no company name can become markup."""
    data = json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")
    return (ROOT / "page.html").read_text(encoding="utf-8").replace("/*DATA*/null", data)


def read_symbols(file):
    text = Path(file).read_text(encoding="utf-8-sig").replace(",", " ").split()
    return list(dict.fromkeys(x.upper().removeprefix("NSE:") for x in text))


def scope(uni, o):
    """(the stocks to scan, a line for the page)"""
    want = read_symbols(o.file) if o.file else list(uni)
    if missing := [s for s in want if s not in uni]:
        print(f"Not in the NSE stock list, left out: {' '.join(missing)}")
    pick = sorted(s for s in want if s in uni)[:o.limit]
    if not pick:
        raise Stop("No stock to scan")
    return {s: uni[s] for s in pick}, f"{Path(o.file).stem if o.file else 'NSE'}, {len(pick)} stocks"


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__)
    sub = a.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe").add_argument("symbol")
    c = sub.add_parser("check"); c.add_argument("symbols", nargs="*"); c.add_argument("--file")
    for name in ("find", "emerging"):
        p = sub.add_parser(name)
        p.add_argument("--file", help="scan only the symbols in this text file, such as Nifty 500")
        p.add_argument("--limit", type=int, help="scan only this many stocks, for a trial")
    o = a.parse_args(argv)
    try:
        L = json.loads((ROOT / "limits.json").read_text(encoding="utf-8"))
        source.token()
        api, uni, pledge = source.Upstox(L), source.universe(), source.pledges()
        if o.cmd == "probe":
            s = o.symbol.upper()
            if s not in uni:
                raise Stop(f"{s} not found in the NSE stock list")
            for k, v in source.full_facts(api, uni[s][0], pledge.get(s)).items():
                print(f"{'MISSING' if v in (None, {}) else 'ok':8}{k}: {v}")
        elif o.cmd == "check":
            syms = list(dict.fromkeys([x.upper().removeprefix("NSE:") for x in o.symbols] + (read_symbols(o.file) if o.file else [])))
            if not syms:
                raise Stop("Give stock symbols or --file")
            save(add_news(api, check(api, uni, syms, L, pledge, saved_sector_pe())), "check", L)
        elif o.cmd == "emerging":
            part, label = scope(uni, o)
            themes = json.loads((ROOT / "themes.json").read_text(encoding="utf-8"))
            rows, groups = emerging(api, part, L, pledge, themes)
            save(add_news(api, rows), "emerging", L, groups=groups, trial=bool(o.limit), label=label)
        else:
            part, label = scope(uni, o)
            rows, funnel = find(api, part, L, pledge, saved_sector_pe())
            save(add_news(api, rows), "find", L, funnel, trial=bool(o.limit), label=label)
    except (Stop, OSError) as e:
        sys.exit(f"STOPPED: {e}")


if __name__ == "__main__":
    main()
