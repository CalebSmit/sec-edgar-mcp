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
            h = str(c)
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
    if sources:
        ws = wb.create_sheet("Sources")
        cols = list(dict.fromkeys(k for r in sources for k in r))
        ws.append(cols)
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
