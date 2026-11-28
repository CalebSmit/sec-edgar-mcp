"""Excel output an analyst can use as is: scaled to millions, formatted, with a Sources sheet.

Every analysis returns rows of raw numbers (dollars, decimals). Here each column
is recognised by its name and given a scale and number format: money in millions
with negatives in brackets, margins and growth as percentages, multiples as
"x", basis points and days as whole numbers. Headers are frozen and columns
sized. A Sources sheet lists every filing used, with links.
"""
from __future__ import annotations

import re

MONEY = re.compile(r"\(\$M\)|^(revenue|ebitda|ltm_ebitda|debt|cash|nci_pref|ev|mcap|price_effect|share_count_effect|debt_effect|"
                   r"cash_effect|nci_pref_effect|ebitda_growth_effect|multiple_effect|ev_change)(_|$)", re.I)
PCT = re.compile(r"margin|growth|rate|roic|roe\b|^roe|/ revenue|cagr", re.I)
MULT = re.compile(r"/ ebitda|/ interest|/ equity|current ratio|capex / d&a|^ev_ebitda", re.I)
WHOLE = re.compile(r"bps|days", re.I)
SHARES = re.compile(r"^shares_", re.I)
PRICE = re.compile(r"^price_(prior|latest)$", re.I)


def _kind(name: str) -> str:
    n = str(name)
    if WHOLE.search(n):
        return "whole"
    if MULT.search(n):
        return "mult"
    if PCT.search(n) and "($M)" not in n:
        return "pct"
    if MONEY.search(n):
        return "money"
    if SHARES.search(n):
        return "shares"
    if PRICE.search(n):
        return "price"
    return ""


FMT = {"money": '#,##0.0;(#,##0.0);"-"', "pct": '0.0%;-0.0%;"-"', "mult": '0.0"x";-0.0"x";"-"', "whole": '#,##0;-#,##0;"-"',
       "shares": '#,##0.0', "price": '#,##0.00'}


WORDS = {"ebitda": "EBITDA", "ebit": "EBIT", "ev": "EV", "ltm": "LTM", "nci": "NCI", "pref": "preferred", "bps": "bps",
          "sga": "SG&A", "rnd": "R&D", "da": "D&A", "fy": "FY", "roic": "ROIC", "roe": "ROE"}


def pretty(name: str) -> str:
    """basis_latest -> Basis latest; bps_SG&A -> SG&A (bps); ebitda_margin_prior -> EBITDA margin prior.
    Headers that are already words ("Debt / EBITDA") are kept."""
    n = str(name)
    if n.startswith("bps_"):      # before the "already words" test: "bps_Gross margin" has a space
        return n[4:] + " (bps)"
    if " " in n or "/" in n:
        return n
    if n == "change_bps":
        return "Change (bps)"
    parts = [WORDS.get(w.lower(), w) for w in n.split("_")]
    s = " ".join(parts)
    return s[:1].upper() + s[1:]


README = [
    ("What this is", "Figures from SEC EDGAR filings, each sheet from one command of the sec-edgar Skill. Every filing used is "
                     "on the Sources sheet with its link."),
    ("Units", "Money in millions of the reporting currency (USD unless a currency is named); margins and growth as "
              "percentages; multiples as x; basis points (bps) and days as whole numbers."),
    ("EBITDA", "Reported operating income (EBIT) + depreciation and amortization from the cash flow statement. Unadjusted: no "
               "add-backs. Where a company has no operating income line, EBIT = pretax income + interest expense, and the "
               "notes say so."),
    ("LTM", "Last twelve months = fiscal year + current year to date - prior year to date, from the company's own XBRL "
            "statements. The prior period is the filing for the same fiscal period a year earlier."),
    ("Bridge (bps)", "The parts of the EBITDA margin change add up to the change. A positive SG&A, R&D or other figure means "
                     "that cost fell as a share of revenue (it raised the margin)."),
    ("EV", "Price x cover-page shares + debt (no leases) + preferred + noncontrolling interest - cash, from the balance "
           "sheet of the same filing. Captive finance debt is included."),
    ("Blank cells", "The filing does not report that line (for example no interest expense line, so no coverage ratio), or "
                    "the ratio is not meaningful (negative or zero denominator). The Markdown output names the cause."),
    ("Prices", "As supplied by the user, or Yahoo Finance's unofficial endpoint where the price source says so. Use the "
               "firm's licensed source for anything in a report."),
]


def page_setup(ws, header_row: int = 1) -> None:
    """A sheet that prints as a workpaper: landscape, one page wide, the header row repeated on every page,
    the sheet name and page number in the footer. (A reviewer rejected sheets with no print setup.)"""
    try:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = f"{header_row}:{header_row}"
        ws.oddFooter.left.text = "&A"
        ws.oddFooter.right.text = "Page &P of &N"
        ws.oddFooter.center.text = "Source: SEC EDGAR filings (see Sources)"
    except Exception:
        pass


def stamp(wb, title: str) -> None:
    """Who made the file and when, in its properties: the workbook said only "openpyxl"."""
    from datetime import datetime
    try:
        import tools
        wb.properties.creator = f"sec-edgar skill {tools.__version__}"
    except Exception:
        wb.properties.creator = "sec-edgar skill"
    wb.properties.title = title
    wb.properties.created = datetime.now()


def write(path: str, sheets: dict[str, list[dict]], sources: list[dict] | None = None, notes: dict[str, str] | None = None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    for name, rows in sheets.items():
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", name)[:31])
        if not rows:
            ws.append(["No rows."])
            continue
        cols = list(dict.fromkeys(k for r in rows for k in r))
        kinds = {c: _kind(c) for c in cols}
        heads = []
        for c in cols:
            h = pretty(c)
            if kinds[c] == "money" and "($M)" not in h:
                h += " ($M)"
            if kinds[c] == "shares":
                h += " (M)"
            heads.append(h)
        start = 1
        if notes and notes.get(name):
            ws.append([notes[name]])
            ws.cell(1, 1).font = Font(italic=True, color="555555")
            start = 3
            ws.append([])
        ws.append(heads)
        for j in range(1, len(heads) + 1):
            cell = ws.cell(start, j)
            cell.font, cell.fill = head_font, head_fill
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for r in rows:
            out = []
            for c in cols:
                v = r.get(c)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                    if kinds[c] in ("money", "shares"):
                        v = v / 1e6
                else:
                    v = None if v is None or (isinstance(v, float) and v != v) else v
                out.append(v)
            ws.append(out)
            for j, c in enumerate(cols, start=1):
                if kinds[c]:
                    ws.cell(ws.max_row, j).number_format = FMT[kinds[c]]
        ws.freeze_panes = ws.cell(start + 1, 3 if len(cols) > 2 else 2)
        for j, h in enumerate(heads, start=1):
            width = max([len(h) * 0.9] + [len(str(ws.cell(i, j).value or "")) for i in range(start + 1, min(ws.max_row, 60) + 1)])
            ws.column_dimensions[get_column_letter(j)].width = max(9, min(48, width + 2))
        ws.row_dimensions[start].height = 32
        page_setup(ws, start)
    stamp(wb, ", ".join(sheets))
    rm = wb.create_sheet("Read me")
    for k, v in README:
        rm.append([k, v])
        rm.cell(rm.max_row, 1).font = Font(bold=True)
        rm.cell(rm.max_row, 2).alignment = Alignment(wrap_text=True, vertical="top")
    rm.column_dimensions["A"].width, rm.column_dimensions["B"].width = 16, 110
    if sources:
        ws = wb.create_sheet("Sources")
        cols = list(dict.fromkeys(k for r in sources for k in r))
        ws.append([pretty(c) if c != "url" else "Link" for c in cols])
        for j in range(1, len(cols) + 1):
            ws.cell(1, j).font, ws.cell(1, j).fill = head_font, head_fill
        seen = set()
        for r in sources:
            key = tuple(r.get(c) for c in cols)
            if key in seen:
                continue
            seen.add(key)
            ws.append([r.get(c) for c in cols])
            for j, c in enumerate(cols, start=1):
                v = ws.cell(ws.max_row, j).value
                if isinstance(v, str) and v.startswith("https://"):
                    ws.cell(ws.max_row, j).hyperlink = v
                    ws.cell(ws.max_row, j).font = Font(color="0563C1", underline="single")
        for j, c in enumerate(cols, start=1):
            ws.column_dimensions[get_column_letter(j)].width = 14 if c != "url" else 90
        ws.freeze_panes = "A2"
    wb.save(path)
    return path


def sources_from_md(md: str) -> list[dict]:
    """The rows of every "Sources (SEC EDGAR)" table in an analysis's Markdown output."""
    out, cols, on = [], [], False
    for line in md.splitlines():
        if line.startswith("**Sources"):
            on, cols = True, []
            continue
        if on and line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if set("".join(cells)) <= set("-: "):
                continue
            if not cols:
                cols = [c.lower().replace(" ", "_") for c in cells]
                continue
            out.append(dict(zip(cols, cells)))
        elif on and line.strip() and not line.startswith("|"):
            on = False
    return out


# ---------- a live multiples sheet ----------
LIVE_COLS = [  # header, key in the record, kind; "=" starts a formula built per row
    ("Ticker", "ticker", ""), ("Company", "company", ""), ("Currency", "currency", ""), ("Latest period", "basis", ""),
    ("Price", "price", "input"), ("Shares (M)", "shares", "shares"), ("Market cap (M)", "=mcap", "money"),
    ("Debt (M)", "debt", "money"), ("Preferred + NCI (M)", "pref_nci", "money"), ("Cash (M)", "cash", "money"),
    ("EV (M)", "=ev", "money"), ("LTM revenue (M)", "ltm_revenue", "money"), ("LTM EBITDA (M)", "ltm_ebitda", "money"),
    ("LTM EBIT (M)", "ltm_ebit", "money"), ("LTM net income (M)", "ltm_net_income", "money"), ("Book equity (M)", "book_equity", "money"),
    ("EV / Revenue", "=EV/L", "mult"), ("EV / EBITDA", "=EV/M", "mult"), ("EV / EBIT", "=EV/N", "mult"),
    ("P / E", "=MC/O", "mult"), ("P / B", "=MC/P", "mult"), ("Debt / EBITDA", "=DEBT/M", "mult"),
    # what a reviewer asks of each row: where the price came from, how old the share count is, which lines are in EV
    ("Price source", "price_source", ""), ("Shares as of", "shares_date", ""), ("Balance sheet date", "balance_sheet_date", ""),
    ("Debt lines used", "debt_lines", ""), ("Cash lines used", "cash_lines", ""), ("Flags", "flags", ""),
]       # (P / TBV is in the Markdown table; the sheet keeps book equity, from which it follows)


def write_multiples(path: str, rows: list[dict], sources: list[dict] | None = None, note: str = "", append: bool = False) -> str:
    """The multiples table with live formulas: change a price (blue) and market cap, EV, every multiple and
    the statistics recalculate. A multiple with a zero or negative denominator shows "n/m", which the
    statistics (MEDIAN, AVERAGE, QUARTILE.INC) skip. Banks and insurers show "n/m" for EV multiples."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter as L

    if append:      # into a workbook already written (the pack), as its first sheet
        from openpyxl import load_workbook
        wb = load_workbook(path)
        ws = wb.create_sheet("Trading multiples", 0)
        sources = None
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Trading multiples"
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    r0 = 1
    if note:
        ws.append([note])
        ws.cell(1, 1).font = Font(italic=True, color="555555")
        ws.append([])
        r0 = 3
    ws.append([h for h, _, _ in LIVE_COLS])
    for j in range(1, len(LIVE_COLS) + 1):
        ws.cell(r0, j).font, ws.cell(r0, j).fill = head_font, head_fill
    col = {key: L(j) for j, (_, key, _) in enumerate(LIVE_COLS, start=1)}
    first = r0 + 1
    for i, rec in enumerate(rows):
        r = first + i
        out = []
        for h, key, kind in LIVE_COLS:
            if key == "=mcap":
                out.append(f"={col['price']}{r}*{col['shares']}{r}")
            elif key == "=ev":
                out.append('="n/m"' if rec.get("financial") else
                           f"={col['=mcap']}{r}+N({col['debt']}{r})+N({col['pref_nci']}{r})-N({col['cash']}{r})")
            elif key.startswith("="):
                num, den = key[1:].split("/")
                numc = col["=ev"] if num == "EV" else col["debt"] if num == "DEBT" else col["=mcap"]
                denc = L({"L": 12, "M": 13, "N": 14, "O": 15, "P": 16}[den])
                if num == "EV" and rec.get("financial"):
                    out.append('="n/m"')
                else:
                    # over 100x (a denominator near zero) is "n/m", as in the Markdown, so the statistics skip it
                    cap = h in ("EV / EBITDA", "EV / EBIT", "P / E")
                    ratio = f"{numc}{r}/{denc}{r}"
                    body = f'IF({ratio}>100,"n/m",{ratio})' if cap else f'IF({ratio}>25,"n/m",{ratio})' if num == "DEBT" else ratio
                    if num == "DEBT" and rec.get("financial"):
                        out.append('="n/m"')
                    else:
                        out.append(f'=IF(AND(ISNUMBER({numc}{r}),ISNUMBER({denc}{r}),N({denc}{r})>0),{body},"n/m")')
            else:
                v = rec.get(key)
                if kind in ("money", "shares") and isinstance(v, (int, float)) and v == v:
                    v = v / 1e6
                out.append(v)
        ws.append(out)
        for j, (h, key, kind) in enumerate(LIVE_COLS, start=1):
            c = ws.cell(r, j)
            if kind == "input":
                c.font = Font(color="0000FF")
                c.number_format = FMT["price"]
            elif kind:
                c.number_format = FMT["mult" if kind == "mult" else "money" if kind == "money" else "shares"]
    last = first + len(rows) - 1
    stats = [("High", "MAX({rng})"), ("75th percentile", "QUARTILE({rng},3)"), ("Median", "MEDIAN({rng})"),
             ("Mean", "AVERAGE({rng})"), ("25th percentile", "QUARTILE({rng},1)"), ("Low", "MIN({rng})")]
    ws.append([])
    mult_cols = [j for j, (_, _, kind) in enumerate(LIVE_COLS, start=1) if kind == "mult"]
    for lab, fn in stats:
        ws.append([lab])
        r = ws.max_row
        ws.cell(r, 1).font = Font(bold=True)
        for j in mult_cols:
            rng = f"{L(j)}{first}:{L(j)}{last}"
            ws.cell(r, j, f'=IFERROR({fn.format(rng=rng)},"")').number_format = FMT["mult"]
    for j, (h, _, _) in enumerate(LIVE_COLS, start=1):
        ws.column_dimensions[L(j)].width = 30 if h == "Company" else 44 if h.endswith("lines used") or h == "Flags" else max(10, len(h) + 2)
    ws.freeze_panes = ws.cell(first, 3)
    ws.append([])
    ws.append(["Blue cells are inputs: replace a price and everything recalculates. Prices must be in each company's "
               "reporting currency per share. n/m = zero or negative denominator (left out of the statistics)."])
    ws.cell(ws.max_row, 1).font = Font(italic=True, color="555555")
    page_setup(ws, r0)
    if not append:
        stamp(wb, "Trading multiples")
    if sources:
        sw = wb.create_sheet("Sources")
        cols = list(dict.fromkeys(k for s in sources for k in s))
        sw.append([pretty(c) if c != "url" else "Link" for c in cols])
        for s in {tuple(s.get(c) for c in cols): s for s in sources}.values():
            sw.append([s.get(c) for c in cols])
            u = sw.cell(sw.max_row, len(cols)).value
            if isinstance(u, str) and u.startswith("https://"):
                sw.cell(sw.max_row, len(cols)).hyperlink = u
        sw.column_dimensions[L(len(cols))].width = 90
    wb.save(path)
    return path
