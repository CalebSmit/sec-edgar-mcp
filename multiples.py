"""Trading multiples for a comp set: the guideline public company table.

For each company, at the latest filing: market cap (price x cover-page shares),
enterprise value (+ debt + preferred + noncontrolling interest - cash), and LTM
revenue, EBITDA, EBIT and net income from the same snapshot as the margin bridge.
Then EV / revenue, EV / EBITDA, EV / EBIT, P / E and price / book, with the
low, 25th percentile, median, mean, 75th percentile and high across the set.

A multiple whose denominator is zero or negative is "n/m" and left out of the
statistics. Banks and insurers get P/E and P/B only. Prices come from the user
(the firm's licensed source); without them Yahoo's unofficial endpoint is tried
and the output says so.
"""
from __future__ import annotations

import re
import statistics
from datetime import date

import analysis
import tools
from tools import UserError, is_num, md_table, money


def _latest(t: str, as_of: str | None = None):
    c = tools.company(t)
    fl = analysis._forms(c, as_of=as_of)
    if not fl:
        raise UserError(f"{c.name} has no 10-K, 10-Q, 20-F or 40-F on EDGAR.")
    return c, analysis.latest_snapshot(c, fl)


def _q(vals: list[float], p: float) -> float:
    s = sorted(vals)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


METRICS = [("EV / Revenue", "ev", "revenue"), ("EV / EBITDA", "ev", "ebitda"), ("EV / EBIT", "ev", "ebit"),
           ("P / E", "mcap", "net_income"), ("P / B", "mcap", "equity"), ("P / TBV", "mcap", "tangible"),
           ("Debt / EBITDA", "debt", "ebitda")]
# A multiple over 100x says the denominator is near zero, not that the company is worth it: Alkami's 508x and
# Procore's 195x EV / EBITDA had made the mean of a software set 132x. Shown, marked, left out of the statistics.
NM_ABOVE = {"EV / EBITDA": 100.0, "EV / EBIT": 100.0, "P / E": 100.0, "Debt / EBITDA": 25.0}


def multiples(tickers: list[str], prices: dict | None = None, as_of: str | None = None) -> tuple[str, list[dict]]:
    ts = [t.strip().upper() for t in tickers if t.strip()][:25]
    if not ts:
        raise UserError("Give at least one ticker.")
    prices = {k.upper(): v for k, v in (prices or {}).items()}
    on = date.fromisoformat(as_of) if as_of else date.today()
    _, res = analysis._run_all(ts, lambda t: _latest(t, as_of))
    rows, data, errors, sources, notes, used = [], [], [], [], [], []
    yahoo = starred = False
    vals = {m: [] for m, _, _ in METRICS}
    for t in ts:
        r = res[t]
        if isinstance(r, Exception):
            errors.append(f"- {t}: {r}")
            continue
        c, s = r
        cur = s.get("currency", "USD")
        p = prices.get(t)
        p = p[0] if isinstance(p, (list, tuple)) else p
        psrc = "supplied"
        if p is None:
            if cur != "USD":
                errors.append(f"- {t}: reports in {cur}; pass its price in {cur} per ordinary share (a US quote is often an ADR).")
                continue
            p, d = analysis.yahoo_close(t, on)
            p = round(p, 2) if is_num(p) else p      # the endpoint returns 336.9500122070312
            psrc, yahoo = f"Yahoo close of {d} (unofficial)", True
        if not is_num(p) or not is_num(s["shares"]):
            errors.append(f"- {t}: no " + ("price" if not is_num(p) else "share count on the cover page") + ".")
            continue
        L, B = s["lines"], s["bs"]
        mcap = float(p) * s["shares"]
        kind = analysis.financial_kind(c)
        ev = None if kind else mcap + (B["debt"] or 0) + (B["pref"] or 0) + (B["nci"] or 0) - (B["cash"] or 0)
        base = {"ev": ev, "mcap": mcap, "debt": None if kind else (B["debt"] or 0.0)}
        if is_num(L.get("disc_ops")) and is_num(L.get("net_income_cont")) and abs(L["disc_ops"]) > 0.02 * max(abs(L["net_income_cont"]), 1):
            notes.append(f"{t}: P/E on income from continuing operations ({money(L['net_income_cont'])}); net income including "
                         f"discontinued operations was {money(L['net_income'])}")
        ni = L.get("net_income_cont") if is_num(L.get("net_income_cont")) else L.get("net_income")
        dens = {"revenue": L.get("revenue"), "ebitda": L.get("ebitda"), "ebit": L.get("ebit"), "net_income": ni,
                "equity": B.get("equity"), "tangible": B.get("tangible_equity")}
        row = [t + (f" ({cur})" if cur != "USD" else ""), s["basis"].replace(" ended ", " "), f"{float(p):,.2f}", money(mcap), money(ev),
               money(L.get("revenue")), "n/m" if kind else money(L.get("ebitda"))]
        rec = {"ticker": t, "company": c.name, "currency": cur, "basis": s["basis"], "price": float(p), "price_source": psrc,
               "shares": s["shares"], "market_cap": mcap, "ev": ev, "ltm_revenue": dens["revenue"], "ltm_ebitda": dens["ebitda"],
               "ltm_ebit": dens["ebit"], "ltm_net_income": dens["net_income"], "book_equity": dens["equity"],
               "debt": B["debt"] if B["debt"] is not None or kind else 0.0, "pref_nci": (B["pref"] or 0) + (B["nci"] or 0), "cash": B["cash"], "financial": bool(kind),
               "balance_sheet_date": s["bs_date"], "filing": s["filing"].accession_no,
               "shares_date": str(s.get("shares_date") or "")[:10],
               "debt_lines": "; ".join(B["lines"]["Debt"]) or "none found", "cash_lines": "; ".join(B["lines"]["Cash"]),
               "nci_pref_lines": "; ".join(B["lines"]["Noncontrolling interest"] + B["lines"]["Preferred"])}
        used.append(f"- {t} ({c.name}): debt {money(B['debt'])} = {rec['debt_lines']}; cash {money(B['cash'])} = {rec['cash_lines'] or 'none found'}"
                    + (f"; preferred + NCI {money(rec['pref_nci'])} = {rec['nci_pref_lines']}" if rec["pref_nci"] else "")
                    + f"; {s['shares'] / 1e6:,.1f}M shares at {rec['shares_date'] or 'the cover date'}; price {psrc}")
        for m, num, den in METRICS:
            a, b = base[num], dens[den]
            x = a / b if is_num(a) and is_num(b) and b > 0 else None
            if den == "tangible" and is_num(b) and is_num(B.get("equity")) and B["equity"] > 0 and b < 0.15 * B["equity"]:
                x = None      # tangible book a sliver of book (Xylem: 2,101x): n/m, as for an acquisitive industrial
            high = x is not None and x > NM_ABOVE.get(m, 1e12)
            row.append("n/m" if x is None else f"{x:.0f}x*" if high else f"{x:.1f}x")
            rec[m] = x
            if high:
                starred = True
            elif x is not None:
                vals[m].append(x)
        pre, ebit_, intr = L.get("pretax"), L.get("ebit"), L.get("interest_eff") or L.get("interest") or 0
        if is_num(pre) and is_num(ebit_) and pre > 0 and abs(pre - (ebit_ - intr)) > 0.20 * pre:
            # Blue Bird's P/E of 6.4x rested on a $160.5M non-taxable remeasurement gain
            notes.append(f"{t}: non-operating items are {money(pre - (ebit_ - intr))} ($M) of pretax income {money(pre)}: "
                         "P/E rests on them (a gain, a remeasurement, investment income); check footnotes before using it")
        ebitda_ = L.get("ebitda")
        for _cpt, (lab_, v_) in (s.get("between") or {}).items():
            # Otter Tail's "Legal Settlement Expenses" of 103.5 took its LTM EBITDA from 422 to 319 with no word
            if is_num(v_) and is_num(ebitda_) and ebitda_ and abs(v_) > 0.05 * abs(ebitda_) and re.search(
                    r"(?i)settlement|litigation|impairment|restructur|gain on (the )?(sale|dispos)|loss on (the )?(sale|dispos)|"
                    r"merger|acquisition[- ]related|transaction (and|costs)|integration|separation|goodwill", lab_):
                notes.append(f"{t}: EBITDA of {money(ebitda_)} is after \"{lab_}\" of {money(abs(v_))} "
                             f"({'a charge' if v_ > 0 else 'income or a gain'}): a line an analyst may normalize; it is not adjusted here")
        eq, ni_ = L.get("equity_income"), L.get("net_income")
        if is_num(eq) and is_num(ni_) and ni_ and abs(eq) > 0.25 * abs(ni_):
            # Constellation's P/E of 15x in 2019 held Canopy's swings (a loss of 931 in one quarter)
            notes.append(f"{t}: income (loss) from equity-method investments of {money(eq)} is large against net income of "
                         f"{money(ni_)}: P/E rests on an investee's results, and EV holds the investment without its EBITDA")
        # acquisitions inside the LTM window: the figures are not pro forma (Fifth Third and Comerica, PSA and NSA)
        acq = analysis.acquisitions_paid(s)
        deal = [e for e in analysis.events(c, as_of=as_of) if "acquisition" in e]
        if (is_num(acq) and is_num(L.get("revenue")) and L["revenue"] and acq / L["revenue"] > 0.02) or deal:
            notes.append(f"{t}: not pro forma: " + (f"{money(acq)} ($M) paid for acquisitions in the LTM window" if is_num(acq) and acq else
                         "an acquisition or disposal closed in the last 13 months (8-K item 2.01)") +
                         "; the LTM holds the acquired business only from its closing date, while shares and balance sheet are combined")
        if B["debt"] is None and not kind:
            notes.append(f"{t}: no debt line found on the balance sheet; EV counts none.")
        if kind:
            notes.append(f"{t}: {analysis.an(kind)}, so EV multiples are not meaningful; P/E and P/B shown.")
        notes += [f"{t}: {n}" for n in s["notes"] if not (kind and re.match(r"D&A|no D&A|no operating income|EBIT", n))]
        notes += [f"{t}: {n}" for n in analysis.context_flags(c, s, as_of)]
        rec["flags"] = " | ".join(n.split(": ", 1)[1] for n in notes if n.startswith(f"{t}: "))
        rows.append(row)
        data.append(rec)
        for f in s["used"][:1]:
            sources.append(f"| {t} | {f.form} | {f.filing_date} | {tools.period(f)} | {f.accession_no} | {f.homepage_url} |")
    stats = []
    for lab, fn in (("High", max), ("75th percentile", lambda v: _q(v, 0.75)), ("Median", statistics.median),
                    ("Mean", statistics.fmean), ("25th percentile", lambda v: _q(v, 0.25)), ("Low", min)):
        stats.append([f"**{lab}**", "", "", "", "", "", ""] + [f"{fn(vals[m]):.1f}x" if vals[m] else "" for m, _, _ in METRICS])
    head = ["Ticker", "Latest period", "Price", "Market cap ($M)", "EV ($M)", "Revenue ($M)", "EBITDA ($M)"] + [m for m, _, _ in METRICS]
    supplied = all(d_["price_source"] == "supplied" for d_ in data)
    out = ["## Trading multiples, " + ("prices as supplied" if supplied and data else f"prices as of {on.isoformat()}")
           + (f"; filings made public by {as_of}" if as_of else ""), "",
           md_table(head, rows + ([[""] * 7 + [""] * len(METRICS)] + stats if rows else [])), "",
           f"_Statistics over {len(rows)} companies, n/m excluded (negative or zero earnings or book value). EV = price x "
           "cover-page shares + debt + preferred + noncontrolling interest - cash, at the latest balance sheet; LTM figures "
           "as in the margin bridge (EBITDA = operating income + D&A, unadjusted). Market cap and EV are in each company's "
           "reporting currency; multiples are comparable across currencies only if each price is in its own reporting "
           "currency._", ""]
    if starred:
        out += ["_* Over 100x (25x for debt / EBITDA): the denominator is close to zero. Shown for the record, left out of the statistics._", ""]
    if yahoo:
        out += ["**Some prices came from Yahoo Finance's unofficial endpoint.** Check them against the firm's licensed "
                "source, or pass prices (`TICKER=price`).", ""]
    if used:
        # SKILL.md tells Claude to check the debt lines against the debt note; only the ev command printed them
        out += ["**Lines used for EV (check debt against the debt note: `notes TICKER debt`)**", ""] + used + [""]
    if notes:
        out += ["**Notes**", ""] + [f"- {n}" for n in dict.fromkeys(notes)] + [""]
    if errors:
        out += ["**Not included**", ""] + errors + [""]
    out += ["---", "**Sources (SEC EDGAR)**", "", "| Ticker | Form | Filed | Period | Accession number | URL |",
            "|---|---|---|---|---|---|"] + sources
    return "\n".join(out), data
