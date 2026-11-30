"""Ratios and trends for one company or a comp set, from the filed statements.

The lines come from each 10-K's own income statement, cash flow statement and
balance sheet (analysis.statements, matched by standardized concept), the same
path as the margin bridge, so the two never disagree. The SEC's pooled company
facts were tried first and dropped: a company's facts can carry a tag for a
narrower line than the statement shows (Caterpillar's cost of goods sold came
out at 0.1% of revenue, so inventory days read 135,087).

Fiscal years come from the latest 10-K and older ones as needed (each carries
three years of income and cash flow, two balance sheets); a restated year takes
the newest filing's figure. LTM = latest FY + current YTD - prior YTD from the
latest 10-Q, with its balance sheet. Every formula is printed under the table.
"""
from __future__ import annotations

import re
from datetime import date

import analysis
import tools
from tools import UserError, is_num, md_table, money, pct


NOTES: dict = {}      # ticker -> notes as a list, for the pack


def _cols(df, kind):
    return [c for c in df.columns if str(c).endswith(f"({kind})")]


def _inst_cols(df):
    cols = [c for c in df.columns if tools.PERIOD_COL.match(str(c)) and "(" not in str(c)] or \
           [c for c in df.columns if tools.PERIOD_COL.match(str(c))]
    return sorted(cols, key=lambda c: str(c)[:10], reverse=True)      # newest first, whatever order the filing uses


def _std(df, col, *stds, biggest=True):
    for s in stds:
        v = analysis._std(df, col, s, biggest)
        if is_num(v):
            return v
    return None


def flow_lines(inc, cf, icol, ccol) -> dict:
    L = analysis.income_lines(inc, icol)
    cost = lambda v: abs(v) if is_num(v) else None
    L["tax"] = _std(inc, icol, "IncomeTaxes")
    # what a bank is measured on (a simulated analyst valuing a community bank got none of them)
    L["nii"] = analysis._concept(inc, icol, "InterestIncomeExpenseNet")
    L["nonint_income"] = analysis._concept(inc, icol, "NoninterestIncome")
    L["nonint_expense"] = analysis._concept(inc, icol, "NoninterestExpense")
    L["net_income"] = analysis.net_income(inc, icol)
    if cf is not None and ccol is not None:
        L["da"] = analysis.da_line(cf, ccol)[0]
        L["cfo"] = _std(cf, ccol, "NetCashFromOperatingActivities")
        L["capex"] = cost(_std(cf, ccol, "CapitalExpenses"))
        # Software a company builds and capitalizes is capital spending too: Procore's free cash flow was
        # 355.5 without its 70.4 of capitalized software development, 285.1 with it.
        soft = [abs(r.get(ccol)) for _, r in cf.iterrows() if is_num(r.get(ccol)) and r.get("standard_concept") != "CapitalExpenses"
                and (str(r["concept"]).split("_")[-1] in ("PaymentsToDevelopSoftware", "PaymentsForSoftware", "PaymentsToAcquireSoftware")
                     or re.search(r"(?i)capitaliz\w+ (internal[- ]use )?software|software development costs", str(r.get("label", ""))))
                and not re.search(r"(?i)amortization|impairment|stock|share", str(r.get("label", "")))]
        if soft:
            L["capex"] = (L["capex"] if is_num(L["capex"]) else 0.0) + sum(soft)
        L["dividends"] = cost(_std(cf, ccol, "CommonDividendsPaid"))
        L["buybacks"] = _std(cf, ccol, "EquityExpenseIncome(BuybackIssued)")     # net of issuance; negative = cash out
        L["sbc"] = _std(cf, ccol, "StockBasedCompensationCF")
    return L


def stock_lines(bs, col) -> dict:
    b = analysis.balance_lines(bs, col)
    return {"debt": b["debt"], "cash": b["cash"],
            "equity": _std(bs, col, "AllEquityBalance", "AllEquityBalanceIncludingMinorityInterest"),
            "assets": _std(bs, col, "Assets"), "cur_assets": _std(bs, col, "CurrentAssetsTotal"),
            "cur_liab": _std(bs, col, "CurrentLiabilitiesTotal"), "receivables": _std(bs, col, "TradeReceivables"),
            "inventory": _std(bs, col, "Inventories"), "payables": _std(bs, col, "TradePayables"),
            "goodwill": _std(bs, col, "Goodwill")}


def _ebit(L):
    return analysis.built_ebit(L)


def _div(a, b):
    return a / b if is_num(a) and is_num(b) and b != 0 else None


BANK_BLANK = ("EBITDA ($M)", "EBITDA margin", "Debt / EBITDA", "Net debt / EBITDA", "EBIT / interest", "ROIC (after tax)",
              "Gross margin", "DSO (days)", "DIO (days)", "DPO (days)", "Current ratio", "Free cash flow ($M)", "FCF margin",
              # a bank's "revenue" tag is its fee income (Ames National: 10.1 against 87.1 of interest income), so
              # every ratio on it printed nonsense: EBIT margin 341%, net margin 252%
              "Revenue ($M)", "EBIT margin", "Net margin", "CapEx / revenue", "CapEx / D&A", "SBC / revenue", "Debt / equity",
              "Debt ($M)", "Cash ($M)")      # a bank's borrowings and cash are its stock in trade, and tagged unevenly


def compute(L: dict, B: dict, days: float = 365.0) -> dict:
    ebit, _ = _ebit(L)
    gp = L.get("gross_profit") if is_num(L.get("gross_profit")) else (
        L["revenue"] - L["cogs"] if is_num(L.get("revenue")) and is_num(L.get("cogs")) else None)
    ebitda = ebit + L["da"] if is_num(ebit) and is_num(L.get("da")) else None
    tax, pre, ni = L.get("tax"), L.get("pretax"), L.get("net_income")
    # Some filers present tax expense as a negative line (Xylem: -20% "rates"). Net income says which it is:
    # pretax - tax = net income when the tax is an expense.
    if is_num(tax) and is_num(pre) and is_num(ni) and tax < 0 and abs((pre + tax) - ni) < abs((pre - tax) - ni):
        tax = -tax
    tax_rate = _div(tax, pre)
    nopat = ebit * (1 - min(max(tax_rate, 0.0), 0.5)) if is_num(ebit) and tax_rate is not None else None
    debt, cash, eq = B.get("debt"), B.get("cash"), B.get("equity")
    invested = debt + eq - (cash or 0) if is_num(debt) and is_num(eq) else None
    fcf = L["cfo"] - L["capex"] if is_num(L.get("cfo")) and is_num(L.get("capex")) else None
    ret = (L.get("dividends") or 0) + (-L["buybacks"] if is_num(L.get("buybacks")) and L["buybacks"] < 0 else 0)
    per_day = lambda num, den: _div(num, den) * days if _div(num, den) is not None else None
    return {
        "Revenue ($M)": L.get("revenue"), "EBITDA ($M)": ebitda, "Free cash flow ($M)": fcf,
        "Gross margin": _div(gp, L.get("revenue")), "EBIT margin": _div(ebit, L.get("revenue")),
        "EBITDA margin": _div(ebitda, L.get("revenue")), "Net margin": _div(L.get("net_income"), L.get("revenue")),
        "FCF margin": _div(fcf, L.get("revenue")),
        "Debt ($M)": debt, "Cash ($M)": cash,
        "Debt / EBITDA": _div(debt, ebitda) if is_num(ebitda) and ebitda > 0 else None,
        "Net debt / EBITDA": _div(debt - (cash or 0), ebitda) if is_num(debt) and is_num(ebitda) and ebitda > 0 else None,
        "EBIT / interest": _div(ebit, L.get("interest_eff")),
        "Debt / equity": _div(debt, eq) if is_num(eq) and eq > 0 else None,
        "Current ratio": _div(B.get("cur_assets"), B.get("cur_liab")),
        "ROIC (after tax)": _div(nopat, invested) if is_num(invested) and invested > 0 else None,
        "ROE": _div(L.get("net_income"), eq) if is_num(eq) and eq > 0 else None,
        "ROA": _div(L.get("net_income"), B.get("assets")) if is_num(B.get("assets")) and B["assets"] > 0 else None,
        "Total assets ($M)": B.get("assets"),
        "Net interest income ($M)": L.get("nii") if is_num(L.get("nonint_expense")) else None,
        "Noninterest income ($M)": L.get("nonint_income") if is_num(L.get("nonint_expense")) else None,
        "Efficiency ratio": _div(L.get("nonint_expense"), L["nii"] + L["nonint_income"])
        if all(is_num(L.get(k)) for k in ("nii", "nonint_income", "nonint_expense")) and L["nii"] + L["nonint_income"] > 0 else None,
        "Effective tax rate": tax_rate,
        "DSO (days)": per_day(B.get("receivables"), L.get("revenue")),
        "DIO (days)": per_day(B.get("inventory"), L.get("cogs")),
        "DPO (days)": per_day(B.get("payables"), L.get("cogs")),
        "CapEx / revenue": _div(L.get("capex"), L.get("revenue")), "CapEx / D&A": _div(L.get("capex"), L.get("da")),
        "SBC / revenue": _div(L.get("sbc"), L.get("revenue")),
        "Dividends + net buybacks ($M)": ret if (L.get("dividends") is not None or L.get("buybacks") is not None) else None,
    }


KIND = {"Total assets ($M)": "m", "Net interest income ($M)": "m", "Noninterest income ($M)": "m", "Revenue ($M)": "m", "EBITDA ($M)": "m", "Free cash flow ($M)": "m", "Debt ($M)": "m", "Cash ($M)": "m",
        "Dividends + net buybacks ($M)": "m", "Debt / EBITDA": "x", "Net debt / EBITDA": "x", "EBIT / interest": "x",
        "Debt / equity": "x", "Current ratio": "x", "CapEx / D&A": "x", "DSO (days)": "d", "DIO (days)": "d", "DPO (days)": "d"}


def fmt(k, v):
    if v is None:
        return ""
    kind = KIND.get(k, "p")
    return money(v) if kind == "m" else f"{v:.1f}x" if kind == "x" else f"{v:,.0f}" if kind == "d" else pct(v)


def company_ratios(ticker: str, years: int = 3, as_of: str | None = None) -> dict:
    c = tools.company(ticker)
    fl = analysis._forms(c, as_of=as_of)
    tenks = [f for f in fl if f.form.startswith(tools.ANNUAL) and f.form.upper() != "10-KT"]
    if not tenks:
        raise UserError(f"{c.name} has no 10-K, 20-F or 40-F on EDGAR.")
    flows, stocks, used, notes = {}, {}, [], set()
    for k in tenks[:4]:
        st = analysis.statements(k)
        inc, cf, bs = st["inc"], st["cf"], st["bs"]
        new = False
        for col in _cols(inc, "FY"):
            end = str(col)[:10]
            if end not in flows:
                ccol = next((x for x in _cols(cf, "FY") if str(x)[:10] == end), None)
                flows[end] = flow_lines(inc, cf, col, ccol)
                new = True
        for col in _inst_cols(bs):
            end = str(col)[:10]
            if end not in stocks:
                stocks[end] = stock_lines(bs, col)
        if new:
            used.append(k)
        ends = sorted(flows, reverse=True)
        if len(ends) >= years and all(any(abs((date.fromisoformat(s) - date.fromisoformat(e)).days) <= 10 for s in stocks)
                                      for e in ends[:years]):
            break
    ends = sorted(flows, reverse=True)[:years]
    cols = []
    for e in ends:
        b = next((stocks[s] for s in stocks if abs((date.fromisoformat(s) - date.fromisoformat(e)).days) <= 10), {})
        cols.append((f"FY {e}", compute(flows[e], b)))
        if _ebit(flows[e])[1]:
            notes.add(_ebit(flows[e])[1])
        # every blank gets a reason (Salesforce's coverage and Intuit's ROIC were blank without one)
        if not is_num(flows[e].get("da")):
            notes.add("EBITDA is blank: the cash flow statement shows no D&A line (Novartis nets it inside 'non-cash items'); "
                      "find it with notes X depreciation or facts X depreciation")
        if e != ends[0]:
            continue      # "no debt line was found" had been printed for a company with debt: it was about a year long past
        if is_num(flows[e].get("interest")) and is_num(b.get("debt")) and b["debt"] > 0 and flows[e]["interest"] / b["debt"] < 0.015                 and (_ebit(flows[e])[0] or 0) > 0:      # (it had printed beside Craft Brew Alliance's -5.0x)
            notes.add("EBIT / interest is high because interest is under 1.5% of debt: the line may be net of interest income "
                      "(Xylem's 57x); check notes X debt for the gross interest")
        net = flows[e].get("net_interest_exp")
        if not is_num(flows[e].get("interest")) and is_num(net) and net > 0:
            notes.add("EBIT / interest uses net interest expense: the income statement shows interest net of interest income, "
                      "so coverage is somewhat overstated against gross interest (see notes X debt)")
        elif not is_num(flows[e].get("interest")):
            notes.add("EBIT / interest is blank: the income statement has no interest expense line (it may be netted in "
                      "other income; see notes X debt)")
        if is_num(b.get("debt")) and is_num(b.get("equity")) and b["debt"] + b["equity"] - (b.get("cash") or 0) <= 0:
            notes.add("ROIC is blank where cash exceeds debt + equity (invested capital zero or negative)")
        if not is_num(b.get("debt")):
            notes.add("no debt line was found on the balance sheet: debt ratios are blank (the company may have none)")
        if not is_num(flows[e].get("cogs")) and not is_num(flows[e].get("gross_profit")):
            notes.add("no cost of revenue line: gross margin, DIO and DPO are blank")
    # LTM from the latest 10-Q after the latest 10-K
    q = next((f for f in fl if f.form.startswith("10-Q") and str(f.filing_date) > str(tenks[0].filing_date)), None)
    if q is not None:
        # the same continuity test as the margin bridge (Ferguson's changed fiscal year)
        qinc = analysis.statements(q)["inc"]
        qn = next((int(m.group(1)) for x in qinc.columns for m in [re.search(r"\(Q(\d)\)$", str(x))] if m), None)
        gap = (date.fromisoformat(tools.period(q)) - date.fromisoformat(tools.period(tenks[0]))).days
        if qn and abs(gap - 91 * qn) > 25:
            notes.add(f"no LTM: the {q.form} to {tools.period(q)} does not follow the fiscal year to {tools.period(tenks[0])} "
                      "(the fiscal calendar changed)")
            q = None
    if q is not None:
        st, kst = analysis.statements(q), analysis.statements(tenks[0])
        qi, qc = analysis._col(st["inc"], "YTD"), analysis._col(st["cf"], "YTD")
        ki, kc = _cols(kst["inc"], "FY"), _cols(kst["cf"], "FY")
        # the year-earlier YTD column by date, as in the margin bridge (Fortune Brands' stray June column)
        pi, pc = analysis._year_before(st["inc"], qi)[1], analysis._year_before(st["cf"], qc)[1]
        if qi and qc and pi is not None and pc is not None and ki and kc:
            fy = flow_lines(kst["inc"], kst["cf"], ki[0], kc[0])
            cur = flow_lines(st["inc"], st["cf"], qi[0], qc[0])
            pri = flow_lines(st["inc"], st["cf"], pi, pc)
            L = {k: fy[k] + cur.get(k) - pri.get(k) if all(is_num(v) for v in (fy[k], cur.get(k), pri.get(k))) else None for k in fy}
            ni = analysis.common_ltm(analysis.NET_INCOME_CONCEPTS, (kst["inc"], ki[0]), (st["inc"], qi[0]), (st["inc"], pi))
            if ni is not None:
                L["net_income"] = ni
            bcol = _inst_cols(st["bs"])[0]
            cols.insert(0, (f"LTM {str(tools.period(q))[:10]}", compute(L, stock_lines(st["bs"], bcol))))
            used.insert(0, q)
    if not cols:
        raise UserError(analysis.SHORT_YEAR.format(name=c.name, form=tenks[0].form, filed=tenks[0].filing_date))
    fy_rev = [flows[e].get("revenue") for e in ends]
    cagr = None
    if len(fy_rev) >= 2 and all(is_num(v) and v > 0 for v in (fy_rev[0], fy_rev[-1])):
        cagr = (fy_rev[0] / fy_rev[-1]) ** (1 / (len(fy_rev) - 1)) - 1
    kind = analysis.financial_kind(c)
    if kind:
        # Regions' "EBIT / interest 162.4x" printed beside a note saying it means nothing: leave them out
        for _, v in cols:
            for k in BANK_BLANK:
                v[k] = None
        notes.add(f"{analysis.an(kind)}: EBITDA, leverage and coverage ratios are not meaningful; " + analysis.FIN_ADVICE[kind])
    cur = analysis.statements(tenks[0]).get("currency", "USD")
    if cur != "USD":
        notes.add(f"amounts in {cur} millions")
    return {"company": c, "cols": cols, "used": used, "notes": sorted(notes), "cagr": cagr, "cagr_years": len(fy_rev) - 1,
            "currency": cur}


FORMULAS = ("EBITDA = EBIT (operating income as reported) + D&A from the cash flow statement, unadjusted. FCF = cash from "
            "operations - CapEx (purchases of property and equipment plus capitalized software). Debt = short-term debt + current portion + long-term debt from the balance sheet (no leases). "
            "ROIC = EBIT x (1 - effective tax rate, kept within 0-50%) / (debt + equity - cash), on period-end balances. "
            "ROE = net income / period-end equity; ROA = net income / period-end total assets. Efficiency ratio (banks) = "
            "noninterest expense / (net interest income + noninterest income), not tax-equivalent. DSO = receivables / revenue x 365; DIO and DPO use cost of revenue "
            "(period-end balances; LTM uses the latest quarter end, so a seasonal business's days can differ widely between a "
            "fiscal year-end and a quarter-end; DPO on cost of revenue runs high where that cost is mostly people, as in "
            "software). Net buybacks are repurchases net of issuance. A company with a "
            "finance arm (Deere, Caterpillar) carries its debt and, where EBIT is built from pretax income, its interest: "
            "leverage and coverage then mix the industrial and the lending business.")


def ratios(tickers: list[str], years: int = 3, as_of: str | None = None) -> tuple[str, list[dict]]:
    ts = [t.strip().upper() for t in tickers if t.strip()][:20]
    if not ts:
        raise UserError("Give at least one ticker.")
    years = max(1, min(int(years or 3), 6))
    _, res = analysis._run_all(ts, lambda t: company_ratios(t, years, as_of))
    out, data, errors, comp, sources = [], [], [], [], []
    for t in ts:
        r = res[t]
        if isinstance(r, Exception):
            errors.append(f"- {t}: {r}")
            continue
        c, cols = r["company"], r["cols"]
        lab0, v0 = cols[0]
        comp.append([t + (f" ({r['currency']})" if r["currency"] != "USD" else ""), lab0] + [fmt(k, v0[k]) for k in ("Revenue ($M)", "EBITDA margin", "EBIT margin", "Net debt / EBITDA",
                                                         "EBIT / interest", "ROIC (after tax)", "FCF margin")]
                    + [pct(r["cagr"]) + (f" ({r['cagr_years']}y)" if r["cagr"] is not None else "")])
        keys = list(v0)
        rows = [[k] + [fmt(k, v[k]) for _, v in cols] for k in keys if any(v[k] is not None for _, v in cols)]
        out += [f"### {t}: {c.name}", "", md_table([""] + [lab for lab, _ in cols], rows), ""]
        NOTES[t] = list(r["notes"])
        if r["notes"]:
            out += ["Notes: " + "; ".join(r["notes"]) + ".", ""]
        for lab, v in cols:
            data.append({"ticker": t, "company": c.name, "period": lab, **v})
        for f in r["used"]:
            sources.append(f"| {t} | {f.form} | {f.filing_date} | {tools.period(f)} | {f.accession_no} | {f.homepage_url} |")
    head = ["## Ratios from the filed statements" + (f" (filings made public by {as_of})" if as_of else ""), ""]
    if comp:
        head += [md_table(["Ticker", "Latest", "Revenue ($M)", "EBITDA margin", "EBIT margin", "Net debt / EBITDA", "EBIT / interest",
                           "ROIC", "FCF margin", "Revenue CAGR (FY)"], comp), ""]
    head += [f"_{FORMULAS}_", ""]
    if errors:
        head += ["**Not included**", ""] + errors + [""]
    src = ["---", "**Sources (SEC EDGAR)**", "", "| Ticker | Form | Filed | Period | Accession number | URL |", "|---|---|---|---|---|---|"] + sources
    return "\n".join(head + out + src), data
