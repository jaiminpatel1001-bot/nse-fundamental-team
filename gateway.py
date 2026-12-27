"""Gateway for another engine on the same PC. Only reads saved results: no internet, no token, no other file of this project."""
import json
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"


def fund_vote(stock, max_age_days=7, out=OUT, now=None):
    """stock: symbol, ISIN or instrument key (TCS, NSE:TCS, INE467B01029, NSE_EQ|INE467B01029).
    Always returns dict(verdict, why, made_at, votes); verdict is Strong / Okay / Weak / No data."""
    want = stock.strip().upper().split("|")[-1].removeprefix("NSE:")
    now, best, broken = now or datetime.now().astimezone(), None, []
    for name in ("find.json", "check.json", "emerging.json"):
        try:
            d = json.loads((Path(out) / name).read_text(encoding="utf-8"))
            made = datetime.fromisoformat(d["made_at"])
            for r in d["stocks"]:
                if want in (r["symbol"], r.get("isin")) and (best is None or made > best[0]):
                    best = made, r
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            broken.append(name)
    if best is None:
        return dict(verdict="No data", why=[f"Could not read {', '.join(broken)}" if broken else "Not judged yet"], made_at=None, votes={})
    made, r = best
    if now - made > timedelta(days=max_age_days):
        return dict(verdict="No data", why=[f"Last judged on {made:%d %b %Y}, too old"], made_at=made.isoformat(), votes={})
    return dict(verdict=r["verdict"], why=r["why"], made_at=made.isoformat(), votes=r["votes"])
