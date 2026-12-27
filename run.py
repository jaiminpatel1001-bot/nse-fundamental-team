"""python run.py probe RELIANCE | check TCS INFY | check --file picks.txt | find [--limit 50]"""
import argparse, json, sys
from collections import Counter
from datetime import datetime

import source
from agents import judge, low_returns, stock_finder
from source import ROOT, Stop

ORDER = ["Strong", "Okay", "Weak", "No data"]


def check(api, uni, symbols, L, pledge):
    out = []
    for s in symbols:
        if s not in uni:
            out.append(dict(symbol=s, name="", verdict="No data", why=["Not found in the NSE stock list"], votes={}, scenario=None))
            continue
        isin, name = uni[s]
        out.append(dict(judge(s, source.full_facts(api, isin, pledge.get(s)), L), isin=isin, name=name))
        print(f"{s}: {out[-1]['verdict']}", flush=True)
    return out


def find(api, uni, L, pledge):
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
    return check(api, uni, short, L, pledge), dict(left)


def save(rows, mode, funnel=None):
    rows.sort(key=lambda r: (ORDER.index(r["verdict"]), -sum(v["verdict"] == "good" for v in r["votes"].values()), r["symbol"]))
    now = datetime.now().astimezone().isoformat(timespec="minutes")
    (ROOT / "out").mkdir(exist_ok=True)
    data = dict(made_at=now, mode=mode, source="Upstox Fundamentals API", funnel=funnel, stocks=rows)
    target, tmp = ROOT / "out" / f"{mode}.json", ROOT / "out" / f"{mode}.tmp"
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)  # another program reading it never sees a half-written file
    (ROOT / "out" / f"{mode}.html").write_text(page(data), encoding="utf-8")
    print(f"\n{dict(Counter(r['verdict'] for r in rows))}\nReport: {ROOT / 'out' / (mode + '.html')}")


def page(d):
    """page.html with the data put in; '<' is escaped so no company name can become markup."""
    data = json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")
    return (ROOT / "page.html").read_text(encoding="utf-8").replace("/*DATA*/null", data)


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__)
    sub = a.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe").add_argument("symbol")
    c = sub.add_parser("check"); c.add_argument("symbols", nargs="*"); c.add_argument("--file")
    sub.add_parser("find").add_argument("--limit", type=int, help="scan only this many stocks, for a trial")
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
            text = open(o.file, encoding="utf-8-sig").read().replace(",", " ").split() if o.file else []
            syms = list(dict.fromkeys(x.upper().removeprefix("NSE:") for x in o.symbols + text))
            if not syms:
                raise Stop("Give stock symbols or --file")
            save(check(api, uni, syms, L, pledge), "check")
        else:
            rows, funnel = find(api, dict(sorted(uni.items())[:o.limit]), L, pledge)
            save(rows, "find", funnel)
    except (Stop, OSError) as e:
        sys.exit(f"STOPPED: {e}")


if __name__ == "__main__":
    main()
