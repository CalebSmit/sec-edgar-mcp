"""Who owns the company and what insiders did: Form 4 trades and Schedule 13D/13G holders.

- Insiders: open-market purchases (code P) and sales (code S) from Form 4s
  filed in the window, by insider, with the 10b5-1 plan flag. Grants, option
  exercises and tax withholding are counted apart: they are not a view on the
  price. One request per Form 4, so the newest `max_filings` are read.
- 5% holders: the latest Schedule 13D or 13G from each holder (structured
  XML since the SEC's 2024 rule change, so older paper-style SC 13G filings
  are listed by link only). 13D = may seek to influence the company; 13G =
  passive. Percentages are as of the holder's own event date, not today.
"""
from __future__ import annotations

import concurrent.futures as cf
from collections import defaultdict
from datetime import date, timedelta

import tools
from tools import UserError, md_table, source


def _m(v):
    return "" if v is None else f"{v / 1e6:,.2f}"


def insider_trades(c, days: int = 365, max_filings: int = 80) -> tuple[list, dict, int, int, list[str]]:
    since = (date.today() - timedelta(days=days)).isoformat()
    fl = c.get_filings(form="4")
    if fl is None or not len(fl):
        return [], {}, 0, 0, []
    filings = [f for f in fl.head(max_filings) if str(f.filing_date) >= since]
    by = defaultdict(lambda: {"position": "", "bought": 0.0, "bought_val": 0.0, "sold": 0.0, "sold_val": 0.0, "plan": False, "last": ""})
    other = defaultdict(int)
    read, failed = 0, []

    def load(f):
        try:
            s = f.obj().get_ownership_summary()
            return f, s, s.to_dataframe()
        except Exception:
            return f, None, None
    # one request each; in parallel, the shared limiter keeps the total under the SEC's rate
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        loaded = list(ex.map(load, filings))
    for f, s, df in loaded:
        if df is None:
            failed.append(f.accession_no)
            continue
        read += 1
        for _, r in df.iterrows():
            code = str(r.get("Code", ""))
            name = str(r.get("Insider", "")) or str(getattr(s, "insider_name", ""))
            if code in ("P", "S"):
                d = by[name]
                d["position"] = str(r.get("Position", "") or d["position"])
                sh, val = float(r.get("Shares") or 0), float(r.get("Value") or 0)
                if val != val or sh != sh:      # no price on the form (Procore's founder: 1.7M shares "bought", value nan)
                    val = 0.0 if val != val else val
                    sh = 0.0 if sh != sh else sh
                    d["noprice"] = True
                if code == "P":
                    d["bought"] += sh
                    d["bought_val"] += val
                else:
                    d["sold"] += sh
                    d["sold_val"] += val
                d["plan"] = d["plan"] or bool(getattr(s, "has_10b5_1_plan", False))
                d["last"] = max(d["last"], str(r.get("Date", ""))[:10])
            else:
                other[str(r.get("Transaction Type") or code)] += 1
    more = len([f for f in fl.head(400) if str(f.filing_date) >= since]) - len(filings)
    return [(k, v) for k, v in by.items()], dict(other), read, max(0, more), failed


def holders(c, years: int = 3) -> tuple[list, list]:
    since = (date.today() - timedelta(days=365 * years)).isoformat()
    forms = ["SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G", "SCHEDULE 13G/A"]
    fl = c.get_filings(form=forms)
    latest = {}
    if fl is not None and len(fl):
        recent = [f for f in fl.head(80) if str(f.filing_date) >= since]

        def load(f):
            try:
                o = f.obj()
                return f, o, [getattr(p, "name", str(p)) for p in (o.reporting_persons or [])]
            except Exception:
                return f, None, None
        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            loaded = list(ex.map(load, recent))      # order kept: newest first
        for f, o, who in loaded:
            if o is None:
                continue
            key = who[0] if who else f.accession_no
            if key not in latest:            # newest first: the first seen is the holder's latest
                latest[key] = (f, o, who)
    old = c.get_filings(form=["SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A"])
    old_list = [] if old is None else list(old.head(5))
    return list(latest.values()), old_list


def ownership(ticker: str, days: int = 365, max_filings: int = 80) -> str:
    c = tools.company(ticker)
    trades, other, read, more, failed = insider_trades(c, days, max_filings)
    out = [f"## {c.name}: insiders and 5% holders", ""]
    out += [f"### Insider open-market trades, last {days} days (Form 4)", ""]
    if trades:
        trades.sort(key=lambda kv: -(kv[1]["bought_val"] + kv[1]["sold_val"]))
        rows = [[k, v["position"], f"{v['bought']:,.0f}" if v["bought"] else "", _m(v["bought_val"]) if v["bought"] else "",
                 f"{v['sold']:,.0f}" if v["sold"] else "", _m(v["sold_val"]) if v["sold"] else "",
                 "yes" if v["plan"] else "no", v["last"]] for k, v in trades]
        tb = sum(v["bought_val"] for _, v in trades)
        ts = sum(v["sold_val"] for _, v in trades)
        out += [md_table(["Insider", "Position", "Shares bought", "Bought ($M)", "Shares sold", "Sold ($M)", "10b5-1 plan", "Last trade"], rows), "",
                f"Total: bought {_m(tb)} $M, sold {_m(ts)} $M."]
        if any(v.get("noprice") for _, v in trades):
            out += ["", "_Some rows report shares with no price (" + ", ".join(k for k, v in trades if v.get("noprice"))
                    + "): their dollar value is not in the totals, and a 'purchase' with no price is usually an option "
                    "exercise or a transfer, not a market purchase. Read the Form 4 before citing it._"]
    else:
        out += ["No open-market purchases or sales in the Form 4s read."]
    if other:
        out += ["", "Other Form 4 transactions (not a view on the price): " + "; ".join(f"{k}: {n}" for k, n in sorted(other.items(), key=lambda x: -x[1]))]
    note = f"{read} Form 4s read"
    if more:
        note += f"; {more} older ones in the window were not (pass max_filings higher)"
    if failed:
        note += f"; {len(failed)} could not be parsed"
    out += ["", f"_{note}. A 10b5-1 sale was scheduled in advance and says less about the insider's view._", ""]
    hs, old = holders(c)
    out += ["### 5% holders (latest Schedule 13D or 13G from each, last 3 years)", ""]
    if hs:
        rows = []
        for f, o, who in sorted(hs, key=lambda x: -(float(getattr(x[1], "total_percent", 0) or 0))):
            pct_ = float(getattr(o, "total_percent", 0) or 0)
            kind_ = ("below 5% now (sold, or holdings moved to another entity)" if pct_ < 5 else
                     "passive" if "13G" in f.form else "13D: may seek influence (read Item 4 for the purpose; a deal's seller files one too)")
            rows.append([", ".join(who[:2]), f.form.replace("SCHEDULE ", ""), kind_,
                         f"{float(o.total_percent):.2f}%" if getattr(o, "total_percent", None) is not None else "",
                         f"{int(o.total_shares):,}" if getattr(o, "total_shares", None) else "", str(getattr(o, "event_date", "") or ""),
                         str(f.filing_date), f"[{f.accession_no}]({f.homepage_url})"])
        out += [md_table(["Holder", "Form", "Type", "Percent of class", "Shares", "As of", "Filed", "Filing"], rows), "",
                "_A holder whose latest filing shows under 5% has exited the 5% level. Percentages are of the class on the "
                "holder's own date; they do not add to a total._"]
    else:
        out += ["No structured Schedule 13D or 13G about this company since the SEC's late-2024 format change."]
    if old:
        out += ["", "Older SC 13D/13G filings (text format, not parsed): " + ", ".join(f"[{f.filing_date}]({f.homepage_url})" for f in old)]
    out += ["", "_Institutional holdings from 13F filings are filed by each manager, not the company, and are not searched here. "
            "The proxy statement (read --form \"DEF 14A\", search \"beneficial ownership\") has the full ownership table._"]
    return "\n".join(out) + source(c, note=f"Form 4 and Schedule 13D/13G filings, retrieved {date.today().isoformat()}")
