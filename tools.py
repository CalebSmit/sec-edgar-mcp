"""SEC EDGAR lookups for guideline public company (GPC) work, returned as Markdown.

Every function here takes plain arguments and returns a Markdown string, so it
can be tested without MCP. Every answer ends in a "Source" block naming the
exact filing (company, CIK, form, dates, accession number, sec.gov link), so a
figure in a workpaper can be traced back to the document it came from.

Freshness: edgartools re-fetches a company's filing list and XBRL facts after
30 seconds, so a filing the SEC posted a minute ago is found. Filed documents
never change, so a parsed filing is kept in memory by accession number.
"""
from __future__ import annotations

import math
import os
import re
import threading
from collections import OrderedDict
from datetime import date

# Must be set before edgar is imported: its shared rate limiter reads it once.
# The SEC allows 10 requests a second per IP; 8 leaves headroom when several
# analysts use the server at the same time.
os.environ.setdefault("EDGAR_RATE_LIMIT_PER_SEC", os.environ.get("SEC_RATE_LIMIT_PER_SEC", "8"))

import pandas as pd  # noqa: E402
from edgar import Company, find_company, set_identity  # noqa: E402

_identity_set = False


def configure() -> None:
    """The SEC blocks requests without a User-Agent that names who is asking."""
    global _identity_set
    ua = os.environ.get("SEC_EDGAR_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        raise RuntimeError('Set SEC_EDGAR_USER_AGENT to "Company Name contact@company.com" (the SEC requires it).')
    set_identity(ua)
    _identity_set = True


class UserError(Exception):
    """A problem the analyst can fix (unknown ticker, no such filing): shown as is."""


# ---------- caching parsed filings ----------
# Parsing a 10-K's XBRL takes seconds. A filing is immutable once filed, so the
# parsed object is kept by accession number; which filing is "latest" is always
# looked up fresh.
_LOCK = threading.Lock()
_PARSED: OrderedDict[str, object] = OrderedDict()
_MAX_PARSED = int(os.environ.get("PARSED_FILING_CACHE", "4"))   # each parsed 10-K can hold 50-100 MB


def _cached(key: str, make):
    with _LOCK:
        if key in _PARSED:
            _PARSED.move_to_end(key)
            return _PARSED[key]
    value = make()
    with _LOCK:
        _PARSED[key] = value
        while len(_PARSED) > _MAX_PARSED:
            _PARSED.popitem(last=False)
    return value


# ---------- helpers ----------
def company(ident: str) -> Company:
    ident = (ident or "").strip()
    if not ident:
        raise UserError("Give a ticker, CIK or company name.")
    try:
        c = Company(int(ident) if ident.isdigit() else ident.upper())
    except Exception:
        c = None
    if c is None or getattr(c, "not_found", False):
        raise UserError(f'No SEC registrant found for "{ident}". Try search_company with the name.')
    return c


def latest_filing(c: Company, form: str):
    form = form.upper().strip()
    filings = c.get_filings(form=form)
    f = filings.latest() if filings is not None and len(filings) else None
    if f is None:
        raise UserError(f"{c.name} has no {form} on EDGAR.")
    return f


def parsed(f):
    return _cached("obj:" + f.accession_no, f.obj)


def ticker_of(c: Company) -> str:
    t = getattr(c, "tickers", None) or []
    return t[0] if t else ""


def source(c: Company, f=None, note: str = "") -> str:
    lines = ["\n", "---", "**Source (SEC EDGAR)**", "",
             "| Field | Value |", "|---|---|",
             f"| Company | {c.name} |", f"| CIK | {c.cik} |", f"| Ticker | {ticker_of(c) or 'n/a'} |"]
    if f is not None:
        lines += [f"| Filing type | {f.form} |", f"| Filing date | {f.filing_date} |"]
        por = getattr(f, "period_of_report", None)
        if por:
            lines.append(f"| Period of report | {por} |")
        lines += [f"| Accession number | {f.accession_no} |", f"| URL | {f.homepage_url} |"]
    if note:
        lines += ["", note]
    return "\n".join(lines)


def md_table(header: list[str], rows: list[list[str]]) -> str:
    def cell(x):
        return str(x).replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(cell(h) for h in header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(cell(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not (isinstance(v, float) and math.isnan(v))


def money(v, per_share: bool = False) -> str:
    """USD millions with one decimal; per-share and ratio figures as reported."""
    if not is_num(v):
        return ""
    if per_share:
        return f"{v:,.2f}"
    m = v / 1e6
    s = f"{abs(m):,.1f}"
    return f"({s})" if m < 0 else s


def pct(v) -> str:
    return "" if not is_num(v) else f"{v * 100:.1f}%"


PER_SHARE = re.compile(r"PerShare|EarningsPerShare", re.I)
SHARE_COUNT = re.compile(r"Shares|WeightedAverageNumber", re.I)


def clean_text(s: str) -> str:
    s = (s or "").replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def window(text: str, offset: int, max_chars: int) -> tuple[str, str]:
    """A slice of a long section, and a note saying how to read the rest."""
    text = clean_text(text)
    total = len(text)
    offset = max(0, min(offset, total))
    part = text[offset: offset + max_chars]
    end = offset + len(part)
    note = (f"_Characters {offset:,} to {end:,} of {total:,}. For more, call again with offset={end}._"
            if end < total else f"_Characters {offset:,} to {end:,} of {total:,} (end of section)._")
    return part, note


# ---------- tools ----------
def search_company(query: str) -> str:
    q = (query or "").strip()
    if not q:
        raise UserError("Give a ticker, CIK or company name.")
    cands: list[Company] = []
    looks_like_id = q.isdigit() or re.fullmatch(r"[A-Za-z]{1,5}([.-][A-Za-z])?", q)
    if looks_like_id:
        try:
            cands = [company(q)]
        except Exception:
            cands = []
    others = ""
    if not cands:
        res = find_company(q, top_n=8)
        if res is None or res.empty:
            raise UserError(f'Nothing on EDGAR matches "{q}".')
        ciks = list(res.ciks)[:8]
        cands = [company(str(ciks[0]))]
        if len(ciks) > 1:
            rows = []
            for t, n, k in zip(list(res.tickers)[:8], list(res.results["company"])[:8] if "company" in res.results else [""] * 8, ciks):
                rows.append([t or "", n, k])
            others = "\n\n**Other matches**\n\n" + md_table(["Ticker", "Name", "CIK"], rows[1:])
    c = cands[0]
    fye = str(getattr(c, "fiscal_year_end", "") or "")
    fye_txt = date(2000, int(fye[:2]), int(fye[2:])).strftime("%B %d").replace(" 0", " ") if len(fye) == 4 and fye.isdigit() else fye
    exch = ", ".join(getattr(c, "get_exchanges", lambda: [])() or [])
    rows = [["Name", c.name], ["CIK", c.cik], ["Ticker(s)", ", ".join(c.tickers or []) or "n/a"],
            ["Exchange(s)", exch or "n/a"], ["SIC code", c.sic or "n/a"], ["Industry (SIC description)", c.industry or "n/a"],
            ["Fiscal year end", fye_txt or "n/a"], ["Filer category", getattr(c, "filer_category", "") or "n/a"]]
    out = [f"## {c.name}", "", md_table(["Field", "Value"], rows), "", "**Recent filings**", ""]
    frows = []
    for form in ("10-K", "10-Q", "8-K"):
        fl = c.get_filings(form=form)
        if fl is None or not len(fl):
            frows.append([form, "none on EDGAR", "", ""])
            continue
        for f in list(fl.head(3)):
            frows.append([form, str(f.filing_date), f.accession_no, f.homepage_url])
    out.append(md_table(["Form", "Filed", "Accession number", "URL"], frows))
    return "\n".join(out) + others + source(c)


def get_gpc_business_profile(ticker: str, max_chars: int = 15000, risk_offset: int = 0) -> str:
    c = company(ticker)
    f = latest_filing(c, "10-K")
    tk = parsed(f)
    half = max(2000, max_chars // 2)
    business, bnote = window(getattr(tk, "business", "") or "", 0, half)
    risks, rnote = window(getattr(tk, "risk_factors", "") or "", risk_offset, half)
    out = [f"## {c.name}: business profile from the {f.form} filed {f.filing_date}", "",
           "Read for: products and services, end markets, customers and concentration, geography, competition.", "",
           "### Item 1. Business", "", business or "_Item 1 could not be found in this filing._", "", bnote, "",
           "### Item 1A. Risk Factors", "", risks or "_Item 1A could not be found in this filing._", "", rnote]
    return "\n".join(out) + source(c, f)


PERIOD_COL = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _as_reported(statements: list, years: int) -> str:
    """One statement as the company presented it in its latest 10-K, older years filled from earlier 10-Ks.

    The latest filing sets the lines, their order, labels and indents. A year
    the latest filing does not show is taken from an older filing, matched by
    XBRL concept; where a year appears in more than one filing, the newest
    filing's (possibly restated) figure is kept. Segment and other breakdown
    rows are left out (get_segment_and_mda has them).

    This replaced SEC "company facts" as the source: that pooled data mapped
    Caterpillar's cost of revenue to $49M (a 99.9% gross margin) in testing.
    """
    frames = []
    for st in statements:
        df = st.to_dataframe()
        if "dimension" in df.columns:
            df = df[~df["dimension"].astype(bool)]
        frames.append(df)
    base = frames[0]
    cols: list[str] = []
    values: dict[str, dict[str, float]] = {}
    for df in frames:
        new = [col for col in df.columns if PERIOD_COL.match(str(col)) and col not in cols]
        cols += new
        for _, r in df.iterrows():
            d = values.setdefault(r["concept"], {})
            for col in new:
                if col not in d and is_num(r.get(col)):
                    d[col] = r[col]
    cols = sorted(cols, key=str, reverse=True)[:years]
    rows, seen = [], set()
    for _, r in base.iterrows():
        if r.get("abstract"):
            rows.append([f"**{r.get('label', r['concept'])}**"] + [""] * len(cols))
            continue
        if r["concept"] in seen:
            continue
        seen.add(r["concept"])
        vals = [values.get(r["concept"], {}).get(col) for col in cols]
        if not any(is_num(v) for v in vals):
            continue
        ps = bool(PER_SHARE.search(str(r["concept"])))
        shares = bool(SHARE_COUNT.search(str(r["concept"]))) and not ps
        indent = "\u2003" * max(0, int(r.get("level") or 0) - 1)
        label = indent + str(r.get("label", r["concept"])) + (" (millions of shares)" if shares else "")
        rows.append([label] + [money(v, per_share=ps) for v in vals])
    # drop headings with nothing under them
    rows = [r for i, r in enumerate(rows) if not r[0].startswith("**") or (i + 1 < len(rows) and not rows[i + 1][0].startswith("**"))]
    return md_table(["USD millions"] + [str(col)[:10] for col in cols], rows)


def _ytd(c: Company, years_note: list[str]) -> str:
    """Year-to-date from the latest 10-Q, plus LTM where the same line is in the 10-K."""
    try:
        q = latest_filing(c, "10-Q")
        k = latest_filing(c, "10-K")
    except UserError:
        return ""
    if str(q.filing_date) <= str(k.filing_date):
        return f"\n\n_The latest 10-K ({k.filing_date}) is newer than the latest 10-Q, so the latest fiscal year is the LTM period._"
    tq, tk = parsed(q), parsed(k)
    out = [f"\n\n### Year to date: {q.form} for the period ended {q.period_of_report} (filed {q.filing_date})", ""]
    for name, getter in (("Income statement", "income_statement"), ("Cash flow statement", "cash_flow_statement")):
        try:
            qd = getattr(tq.financials, getter)().to_dataframe()
            kd = getattr(tk.financials, getter)().to_dataframe()
        except Exception:
            continue
        qd, kd = qd[~qd["dimension"].astype(bool)], kd[~kd["dimension"].astype(bool)]
        ytd = [col for col in qd.columns if str(col).endswith("(YTD)")]
        fy = [col for col in kd.columns if str(col).endswith("(FY)")]
        if len(ytd) < 2 or not fy:
            # Q1 10-Qs have no YTD column: the quarter is the YTD.
            ytd = [col for col in qd.columns if re.search(r"\(Q\d\)$", str(col))][:2]
        if len(ytd) < 2 or not fy:
            continue
        cur, prior, fy0 = ytd[0], ytd[1], fy[0]
        kmap = {r["concept"]: r[fy0] for _, r in kd.iterrows()}
        rows, seen = [], set()
        for _, r in qd.iterrows():
            if r.get("abstract") or r["concept"] in seen:
                continue
            seen.add(r["concept"])
            a, b = r.get(cur), r.get(prior)
            if not (is_num(a) or is_num(b)):
                continue
            ps = bool(PER_SHARE.search(str(r["concept"])))
            f_ = kmap.get(r["concept"])
            ltm = f_ + a - b if not ps and all(is_num(x) for x in (f_, a, b)) else None
            rows.append([str(r.get("label")), money(a, ps), money(b, ps), money(f_, ps) if is_num(f_) else "", money(ltm) if ltm is not None else ""])
        out += [f"**{name}**", "", md_table(["USD millions", cur, prior, f"10-K {fy0}", "LTM"], rows), ""]
    out.append(f"_LTM = latest fiscal year ({k.form} filed {k.filing_date}, accession {k.accession_no}) + current YTD - prior-year YTD, "
               "computed here only where the same XBRL concept appears in both filings; blank where it does not. Per-share figures are not "
               "summed. Check against the filings before relying on it._")
    out.append(source(c, q, ""))
    return "\n".join(out)


def get_financial_statements(ticker: str, years: int = 3) -> str:
    c = company(ticker)
    years = max(1, min(int(years or 3), 10))
    fl = c.get_filings(form="10-K")
    if fl is None or not len(fl):
        raise UserError(f"{c.name} has no 10-K on EDGAR.")
    # A 10-K shows three years of income and cash flow, two of balance sheet.
    need = min(len(fl), max(1, math.ceil(years / 2)), 5)
    filings = list(fl.head(need))
    docs = [parsed(f) for f in filings]
    out = [f"## {c.name}: financial statements, last {years} fiscal years as reported", "",
           "From the company's own XBRL statements in its 10-Ks: the latest filing's lines and labels, earlier years from earlier "
           "10-Ks where needed (the newest figure wins if a year was restated). USD millions except per-share figures. Columns "
           "are fiscal years, labelled by the date they end.", ""]
    for name, getter in (("Income statement", "income_statement"), ("Balance sheet", "balance_sheet"),
                         ("Cash flow statement", "cash_flow_statement")):
        try:
            sts = [getattr(d.financials, getter)() for d in docs]
            sts = [x for x in sts if x is not None]
            table = _as_reported(sts, years) if sts else "_Not available._"
        except Exception as e:   # one statement failing should not lose the other two
            table = f"_Could not build the {name.lower()}: {e}_"
        out += [f"### {name}", "", table, ""]
    used = "; ".join(f"{f.form} filed {f.filing_date} (accession {f.accession_no})" for f in filings[1:])
    note = f"Earlier years also from: {used}." if used else ""
    return "\n".join(out) + source(c, filings[0], note) + _ytd(c, [])


def _segment_rows(xb, concepts: list[str]) -> tuple[list[list[str]], list[str]]:
    axes = {"StatementBusinessSegmentsAxis": "Segment", "StatementGeographicalAxis": "Geography",
            "ProductOrServiceAxis": "Product / service"}
    facts = []
    for concept in concepts:
        try:
            facts += xb.facts.query().by_concept(concept).execute()
        except Exception:
            continue
    annual = [f for f in facts if f.get("period_type") == "duration" and f.get("period_start") and f.get("period_end")
              and 330 <= (pd.Timestamp(f["period_end"]) - pd.Timestamp(f["period_start"])).days <= 380 and is_num(f.get("numeric_value"))]
    if not annual:
        return [], []
    ends = sorted({f["period_end"] for f in annual}, reverse=True)[:2]
    table: dict[tuple, dict] = {}
    for f in annual:
        if f["period_end"] not in ends:
            continue
        dims = {k[4:]: v for k, v in f.items() if k.startswith("dim_")}
        kinds = [axes[a] for a in axes if any(k.endswith(a) for k in dims)]
        other = [k for k in dims if not any(k.endswith(a) for a in axes) and not k.endswith("ConsolidationItemsAxis")]
        if len(kinds) != 1 or other:
            continue
        cons = next((v for k, v in dims.items() if k.endswith("ConsolidationItemsAxis")), "")
        if cons and "OperatingSegments" not in cons:
            continue
        member = next(v for k, v in dims.items() if any(k.endswith(a) for a in axes))
        label = member
        for part in str(f.get("full_dimension_label") or "").split(", "):
            head, _, tail = part.partition(": ")
            if tail and head.lower().startswith(("segment", "geograph", "product")):
                label = tail
        if label == member:
            label = re.sub(r"(?<!^)(?=[A-Z])", " ", member.split(":")[-1].removesuffix("Member"))
        metric = "Revenue" if "Revenue" in f["concept"] or "Sales" in f["concept"] else "Operating income"
        key = (kinds[0], label, metric)
        table.setdefault(key, {})[f["period_end"]] = f["numeric_value"]
    rows = []
    for (kind, label, metric), v in sorted(table.items(), key=lambda kv: (kv[0][0], kv[0][2], -(kv[1].get(ends[0]) or 0))):
        cur, prev = v.get(ends[0]), v.get(ends[1]) if len(ends) > 1 else None
        g = (cur / prev - 1) if is_num(cur) and is_num(prev) and prev else None
        rows.append([kind, label, metric, money(cur), money(prev), pct(g)])
    return rows, ends


def get_segment_and_mda(ticker: str, max_chars: int = 15000, offset: int = 0) -> str:
    c = company(ticker)
    f = latest_filing(c, "10-K")
    tk = parsed(f)
    out = [f"## {c.name}: segments and MD&A, {f.form} filed {f.filing_date}", ""]
    try:
        res = _segment_rows(tk.financials.xb, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                                               "SalesRevenueNet", "OperatingIncomeLoss"])
    except Exception:
        res = ([], [])
    if res[0]:
        rows, ends = res
        out += ["### Revenue and operating income by segment, geography and product (XBRL)", "",
                md_table(["Breakdown", "Member", "Measure", f"FY ended {ends[0]}", f"FY ended {ends[1]}" if len(ends) > 1 else "Prior", "Growth"], rows),
                "", "_USD millions. Taken from facts tagged on one breakdown axis only; totals and eliminations are excluded, so rows "
                "need not add to the consolidated figure. Segment operating profit measures are company-defined; read the segment note._", ""]
    else:
        out += ["_No single-axis segment, geography or product facts were tagged in this filing's XBRL; see the MD&A text._", ""]
    text, note = window(getattr(tk, "management_discussion", "") or "", offset, max_chars)
    out += ["### Item 7. Management's Discussion and Analysis", "", text or "_Item 7 could not be found in this filing._", "", note]
    return "\n".join(out) + source(c, f)


def _filing_text(f) -> str:
    text = f.text() or ""
    if f.form.startswith("8-K"):   # the substance of an 8-K (the press release) is usually in exhibit 99
        for a in f.attachments:
            dt = str(getattr(a, "document_type", "") or "")
            if dt.upper().startswith("EX-99") and not getattr(a, "is_binary", lambda: False)():
                try:
                    text += f"\n\n[{dt}]\n\n" + (a.text() or "")
                except Exception:
                    pass
    return text


def search_filing_footnotes(ticker: str, keyword: str, filing_type: str = "10-K", max_matches: int = 8) -> str:
    kw = (keyword or "").strip()
    if len(kw) < 3:
        raise UserError("Give a keyword of three characters or more.")
    c = company(ticker)
    f = latest_filing(c, filing_type)
    text = _cached("text:" + f.accession_no, lambda: clean_text(_filing_text(f)))
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pat = re.compile(re.escape(kw).replace(r"\ ", r"[\s-]+"), re.I)
    hits = [i for i, p in enumerate(paras) if pat.search(p)]
    max_matches = max(1, min(int(max_matches or 8), 25))
    out = [f'## "{kw}" in {c.name}\'s {f.form} filed {f.filing_date}', "",
           f"{len(hits)} paragraph(s) mention it. Showing {min(len(hits), max_matches)}, each with the paragraph before and after.", ""]
    shown = 0
    last_end = -1
    for i in hits:
        if shown >= max_matches:
            break
        lo, hi = max(0, i - 1, last_end + 1), min(len(paras), i + 2)
        if lo >= hi:
            continue
        shown += 1
        block = "\n\n".join(p if len(p) <= 1500 else p[:1500] + " [...]" for p in paras[lo:hi])
        out += [f"### Match {shown} (paragraph {i + 1} of {len(paras)})", "", pat.sub(lambda m: f"**{m.group(0)}**", block), ""]
        last_end = hi - 1
    if not hits:
        out.append("_No matches. Try a shorter or different term (for example \"impair\" rather than \"impairment charge\")._")
    return "\n".join(out) + source(c, f)


def _peer_row(t: str) -> tuple[list[str], str]:
    c = company(t)
    k = latest_filing(c, "10-K")
    fin = parsed(k).financials
    inc = fin.income_statement().to_dataframe()
    cf = fin.cash_flow_statement().to_dataframe()
    inc, cf = inc[~inc["dimension"].astype(bool)], cf[~cf["dimension"].astype(bool)]
    fy = [col for col in inc.columns if str(col).endswith("(FY)")]

    def pick(df, std=(), concepts=(), col=0):
        cols = [x for x in df.columns if str(x).endswith("(FY)")]
        if col >= len(cols):
            return None
        for _, r in df.iterrows():
            if (r.get("standard_concept") in std or any(str(r["concept"]).endswith(x) for x in concepts)) and is_num(r.get(cols[col])):
                return r[cols[col]]
        return None
    notes: list[str] = []
    rev0 = fin.get_revenue(0)
    rev1 = fin.get_revenue(1)
    gp = pick(inc, concepts=("GrossProfit",))
    if gp is None:
        cogs = pick(inc, std=("CostOfGoodsAndServicesSold",))
        gp = rev0 - cogs if is_num(rev0) and is_num(cogs) else None
        if gp is not None:
            notes.append("gross margin is total revenue less cost of revenue (no gross profit line is reported)")
    oi = fin.get_operating_income(0)
    if not is_num(oi):
        notes.append("no operating income line in the income statement, so no operating margin")
    da = pick(cf, std=("DepreciationExpense",), concepts=("DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                                                          "DepreciationAmortizationAndAccretionNet"))
    if da is None:   # a company-specific tag: take the first line labelled depreciation and amortization, and say which
        cols = [x for x in cf.columns if str(x).endswith("(FY)")]
        for _, r in cf.iterrows():
            lab = str(r.get("label", ""))
            if re.search(r"depreciation", lab, re.I) and re.search(r"amorti", lab, re.I) and cols and is_num(r.get(cols[0])):
                da = r[cols[0]]
                notes.append(f'D&A is the line "{lab}"')
                break
    capex = fin.get_capital_expenditures(0)
    g = rev0 / rev1 - 1 if is_num(rev0) and is_num(rev1) and rev1 else None
    fye = str(getattr(c, "fiscal_year_end", "") or "")
    row = [ticker_of(c) or t.upper(), c.name, str(c.sic or ""), fye[:2] + "/" + fye[2:] if len(fye) == 4 else fye,
           fy[0].replace(" (FY)", "") if fy else "", money(rev0), pct(g), pct(gp / rev0) if is_num(gp) and is_num(rev0) and rev0 else "",
           pct(oi / rev0) if is_num(oi) and is_num(rev0) and rev0 else "", money(abs(da)) if is_num(da) else "",
           money(abs(capex)) if is_num(capex) else ""]
    src = f"| {ticker_of(c) or t.upper()} | {c.cik} | {k.form} | {k.filing_date} | {k.accession_no} | {k.homepage_url} |"
    return row, src, (f"- {row[0]}: " + "; ".join(notes) + ".") if notes else ""


def compare_gpc_peers(tickers: list[str]) -> str:
    ts = [t.strip() for t in (tickers or []) if t and t.strip()]
    if not ts:
        raise UserError("Give at least one ticker.")
    ts = ts[:15]
    rows, srcs, errs, notes = [], [], [], []
    for t in ts:
        try:
            r, s, n = _peer_row(t)
            rows.append(r)
            srcs.append(s)
            if n:
                notes.append(n)
        except Exception as e:
            errs.append(f"- {t}: {e}")
    out = ["## Guideline public company comparison (latest fiscal year from each 10-K)", "",
           md_table(["Ticker", "Company", "SIC", "FYE (MM/DD)", "FY end", "Revenue ($M)", "Revenue growth", "Gross margin",
                     "Operating margin", "D&A ($M)", "CapEx ($M)"], rows), "",
           "_From each company's latest 10-K as reported, before any normalization. Fiscal years differ; check FY end before "
           "comparing. D&A is the cash-flow-statement add-back. Total revenue includes any financial-services revenue._"]
    if notes:
        out += ["", "**Lines used**", ""] + notes
    if errs:
        out += ["", "**Not included**", ""] + errs
    out += ["", "---", "**Sources (SEC EDGAR)**", "", "| Ticker | CIK | Form | Filed | Accession number | URL |", "|---|---|---|---|---|---|"] + srcs
    return "\n".join(out)


def list_filings(ticker: str, form: str = "10-K", limit: int = 10) -> str:
    c = company(ticker)
    fl = c.get_filings(form=form.upper().strip()) if form else c.get_filings()
    if fl is None or not len(fl):
        raise UserError(f"{c.name} has no {form} filings on EDGAR.")
    limit = max(1, min(int(limit or 10), 50))
    rows = [[f.form, str(f.filing_date), str(getattr(f, "period_of_report", "") or ""), f.accession_no, f.homepage_url]
            for f in list(fl.head(limit))]
    return f"## {c.name}: {form or 'all'} filings, newest first\n\n" + md_table(
        ["Form", "Filed", "Period", "Accession number", "URL"], rows) + source(c)


def get_filing_section(ticker: str, item: str, form: str = "10-K", offset: int = 0, max_chars: int = 15000) -> str:
    c = company(ticker)
    f = latest_filing(c, form)
    doc = parsed(f)
    want = item.strip()
    if not want.lower().startswith("item"):
        want = "Item " + want
    try:
        text = doc[want]
    except Exception:
        text = None
    if not text:
        items = getattr(doc, "items", []) or []
        raise UserError(f"{want} was not found in {c.name}'s {f.form} filed {f.filing_date}. Items found: {', '.join(items) or 'none'}.")
    part, note = window(str(text), offset, max_chars)
    return f"## {c.name}: {want}, {f.form} filed {f.filing_date}\n\n{part}\n\n{note}" + source(c, f)
