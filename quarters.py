"""Quarter by quarter: revenue, margins and EBITDA for the last eight quarters, with growth on the year.

A twelve-month view hides a turn: two weak quarters inside a good year still show a good LTM. Here
each fiscal quarter stands alone.

- Quarters 1-3 come from each 10-Q's three-month columns (current and year-earlier).
- The fourth quarter is never filed on its own: it is the fiscal year (10-K) less the nine months to
  the third quarter (from a 10-Q's year-to-date column), and is marked "derived".
- 10-Q cash flow statements are year to date only, so a quarter's D&A is this year-to-date figure less
  the previous quarter's. EBITDA = EBIT + that D&A.
"""
from __future__ import annotations

from datetime import date

import analysis
import tools
from tools import UserError, is_num, md_table, money, pct


def _d(s: str) -> date:
    return date.fromisoformat(str(s)[:10])


def _near(m: dict, target: date, tol: int = 12):
    hits = [k for k in m if abs((_d(k) - target).days) <= tol]
    return m[min(hits, key=lambda k: abs((_d(k) - target).days))] if hits else None


def _ebit(L):
    if is_num(L.get("op_income")):
        return L["op_income"]
    if is_num(L.get("pretax")) and is_num(L.get("interest")):
        return L["pretax"] + L["interest"]
    return None


def quarters(ticker: str, n: int = 8, as_of: str | None = None) -> str:
    c = tools.company(ticker)
    fl = analysis._forms(c, as_of=as_of)      # a valuation date: quarters filed after it were not known then
    qs = [f for f in fl if f.form.startswith("10-Q")]
    ks = [f for f in fl if f.form.startswith("10-K")]
    if not qs:
        raise UserError(f"{c.name} files no 10-Q (a foreign filer reports half-years on 6-K, untagged): no quarters.")
    qinc, qlab, ytd, fy, used, qda = {}, {}, {}, {}, [], {}
    for f in qs[:8]:                       # newest first: a later filing's figure for a period wins
        st = analysis.statements(f)
        inc, cf = st["inc"], st["cf"]
        used.append(f)
        for col in [x for x in inc.columns if str(x).endswith(")") and "(Q" in str(x)]:
            end = str(col)[:10]
            if end not in qinc:
                qinc[end], qlab[end] = analysis.income_lines(inc, col), str(col)[-3:-1]
        # Some filers (Salesforce) show a three-month cash flow column beside the year-to-date one: use it
        # as is. Taking "the first column with this date" for the year to date picked it by mistake, and the
        # differences came out negative.
        for col in [x for x in cf.columns if "(Q" in str(x) and not str(x).endswith("(Q1)")]:
            end = str(col)[:10]
            if end not in qda:
                qda[end] = analysis.da_line(cf, col)[0]
        for col in [x for x in inc.columns if str(x).endswith("(YTD)") or "(Q1)" in str(x)]:
            end = str(col)[:10]
            kind = "(YTD)" if str(col).endswith("(YTD)") else "(Q1)"
            ccol = next((x for x in cf.columns if str(x)[:10] == end and str(x).endswith(kind)), None)
            if end not in ytd:
                ytd[end] = (analysis.income_lines(inc, col), analysis.da_line(cf, ccol)[0] if ccol is not None else None)
    for f in ks[:3]:
        st = analysis.statements(f)
        inc, cf = st["inc"], st["cf"]
        used.append(f)
        for col in [x for x in inc.columns if str(x).endswith("(FY)")][:2]:
            end = str(col)[:10]
            ccol = next((x for x in cf.columns if str(x)[:10] == end and str(x).endswith("(FY)")), None)
            if end not in fy:
                fy[end] = (analysis.income_lines(inc, col), analysis.da_line(cf, ccol)[0] if ccol is not None else None)
    rows = {}
    for end, L in qinc.items():
        num = qlab[end]
        if num == "Q1":
            da = (ytd.get(end) or (None, None))[1]
        elif is_num(qda.get(end)):
            da = qda[end]
        else:
            cur, prev = ytd.get(end), _near(ytd, _d(end) - __import__("datetime").timedelta(days=91))
            da = cur[1] - prev[1] if cur and prev and is_num(cur[1]) and is_num(prev[1]) else None
        if is_num(da) and da < 0:      # never print a negative D&A: the two figures were not like for like
            da = None
        rows[end] = (num, L, da, False)
    for end, (F, fda) in fy.items():           # Q4 = fiscal year - nine months
        nine = _near(ytd, _d(end) - __import__("datetime").timedelta(days=91))
        if not nine:
            continue
        N, nda = nine
        L = {k: F[k] - N[k] if is_num(F.get(k)) and is_num(N.get(k)) else None for k in F}
        q4da = fda - nda if is_num(fda) and is_num(nda) and fda - nda >= 0 else None
        rows.setdefault(end, ("Q4", L, q4da, True))
    if not rows:
        raise UserError(f"No quarterly columns could be read from {c.name}'s 10-Qs.")
    ends = sorted(rows, reverse=True)[: max(4, min(int(n or 8), 16))]
    out_rows, notes = [], set()
    for end in ends:
        num, L, da, derived = rows[end]
        ebit = _ebit(L)
        if not is_num(L.get("op_income")) and is_num(ebit):
            notes.add("EBIT = pretax income + interest expense (no operating income line)")
        ebitda = ebit + da if is_num(ebit) and is_num(da) else None
        rev = L.get("revenue")
        gp = L.get("gross_profit") if is_num(L.get("gross_profit")) else (rev - L["cogs"] if is_num(rev) and is_num(L.get("cogs")) else None)
        ago = next((k for k in rows if abs((_d(end) - _d(k)).days - 364) <= 12), None)
        g = rev / rows[ago][1]["revenue"] - 1 if ago and is_num(rev) and is_num(rows[ago][1].get("revenue")) and rows[ago][1]["revenue"] else None
        div = lambda x: x / rev if is_num(x) and is_num(rev) and rev else None
        out_rows.append([f"{num}{' (derived)' if derived else ''}", end, money(rev), pct(g), pct(div(gp)), money(ebit), pct(div(ebit)),
                         money(da), money(ebitda), pct(div(ebitda))])
    head = ["Quarter", "Ended", "Revenue ($M)", "Growth on the year", "Gross margin", "EBIT ($M)", "EBIT margin", "D&A ($M)",
            "EBITDA ($M)", "EBITDA margin"]
    cur = analysis.statements(qs[0]).get("currency", "USD")
    out = [f"## {c.name}: the last {len(ends)} quarters" + (f" ({cur} millions)" if cur != "USD" else ""), "",
           md_table(head, out_rows), "",
           "_Fiscal quarters from each 10-Q's three-month columns. Q4 is derived: the 10-K's fiscal year less the nine months "
           "to Q3. Quarterly D&A is the cash flow statement's year-to-date figure less the previous quarter's. EBITDA = EBIT "
           "+ D&A, unadjusted. Growth compares with the quarter a year earlier._"]
    if notes:
        out += ["", "Notes: " + "; ".join(sorted(notes)) + "."]
    out += ["", "---", "**Sources (SEC EDGAR)**", "", "| Form | Filed | Period | Accession number | URL |", "|---|---|---|---|---|"]
    out += [f"| {f.form} | {f.filing_date} | {tools.period(f)} | {f.accession_no} | {f.homepage_url} |" for f in used]
    return "\n".join(out)


def many(tickers: list[str], n: int = 8, as_of: str | None = None) -> str:
    """quarters() for each company of a comp set, one after another, with any failures listed at the end."""
    import concurrent.futures as cf
    ts = [t.strip().upper() for t in tickers if t.strip()][:15]
    if not ts:
        raise UserError("Give at least one ticker.")
    if len(ts) == 1:
        return quarters(ts[0], n, as_of)
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {t: ex.submit(quarters, t, n, as_of) for t in ts}
    out, errs = [], []
    for t in ts:
        try:
            out.append(futs[t].result())
        except Exception as e:
            errs.append(f"- {t}: {e}")
    if errs:
        out.append("**Not included**\n\n" + "\n".join(errs))
    return "\n\n".join(out)
